import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
from auth_support import authenticated_client
from upstream import NoRedirect, normalize_url, transport
from upstream_fixture import KEY, mock_upstream


class UpstreamTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'test.db'
        self.app = create_app(self.path)
        self.client = authenticated_client(self.app)

    def tearDown(self):
        self.temp.cleanup()

    def save(self, url='https://example.com/v1', key=KEY, **extra):
        response = self.client.post('/api/upstream', json={'base_url': url, 'api_key': key, **extra})
        self.assertEqual(response.status_code, 200, response.get_json())
        return response.get_json()

    def test_config_persistence_key_retention_and_invalidation(self):
        self.assertFalse(self.client.get('/api/upstream').json['configured'])
        saved = self.save('https://example.com/v1/chat/completions/')
        self.assertEqual(saved['base_url'], 'https://example.com/v1')
        self.assertNotIn(KEY, json.dumps(saved))
        client = authenticated_client(create_app(self.path))
        self.assertEqual(client.get('/api/upstream').json, saved)
        changed = self.save(key='', revision=saved['revision'])
        self.assertNotEqual(changed['revision'], saved['revision'])
        with self.app.extensions['ai4m']['db']() as conn:
            self.assertEqual(conn.execute('SELECT api_key FROM upstream_config').fetchone()[0], KEY)
        response = self.client.post('/api/upstream', json={'base_url':'https://other.example/v1', 'revision':changed['revision']})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.post('/api/upstream/discover', json={'revision':saved['revision']}).status_code, 400)
        self.assertEqual(self.client.post('/api/upstream', json={'base_url':'https://example.com', 'api_key':KEY, 'revision':saved['revision']}).status_code, 409)

    def test_reject_invalid_urls_keys_and_cross_site_writes(self):
        for url in ('file:///etc/passwd', 'https://user:password@example.com', 'https://example.com?key=secret', 'https://example.com/#secret', 'http://example.com:bad', 'http://bad host'):
            with self.subTest(url=url):
                self.assertEqual(self.client.post('/api/upstream', json={'base_url':url, 'api_key':KEY}).status_code, 400)
        self.assertEqual(self.client.post('/api/upstream', json={'base_url':'https://example.com', 'api_key':'bad\nkey'}).status_code, 400)
        self.assertEqual(self.client.post('/api/upstream', json={}, headers={'Origin':'https://evil.example'}).status_code, 403)
        self.assertEqual(normalize_url('https://example.com/custom/v1/responses'), 'https://example.com/custom/v1')

    def test_real_http_discovery_and_smoke_all_four_protocols(self):
        revision = None
        for protocol in ('chat', 'responses', 'anthropic', 'gemini'):
            with self.subTest(protocol=protocol), mock_upstream(protocol) as (url, calls):
                saved = self.save(url, revision=revision)
                revision = saved['revision']
                found = self.client.post('/api/upstream/discover', json={'revision':revision})
                self.assertEqual(found.status_code, 200)
                self.assertTrue(found.json['discovery']['ok'])
                model = 'models/test-model' if protocol == 'gemini' else 'test-model'
                tested = self.client.post('/api/upstream/smoke', json={'revision':revision, 'model':model, 'protocol':'auto'})
                self.assertEqual(tested.status_code, 200)
                self.assertTrue(tested.json['smoke']['ok'], tested.json)
                self.assertEqual(tested.json['smoke']['result']['protocol'], protocol)
                self.assertEqual(tested.json['smoke']['result']['output'], 'OK')
                self.assertNotIn(KEY, json.dumps(tested.json))
                posts = [call for call in calls if call['payload']]
                self.assertTrue(posts)
                self.assertFalse(posts[-1]['payload'].get('stream', False))
                self.assertNotIn(KEY, posts[-1]['path'])

    def test_manual_model_without_discovery(self):
        with mock_upstream('chat', listing=False) as (url, _):
            saved = self.save(url)
            result = self.client.post('/api/upstream/smoke', json={'revision':saved['revision'], 'model':'test-model', 'protocol':'chat'})
            self.assertTrue(result.json['smoke']['ok'])
            updated = self.save(url, revision=saved['revision'])
            self.assertIsNone(updated['smoke'])

    def test_auth_failure_does_not_claim_usable_models(self):
        with mock_upstream() as (url, calls):
            saved = self.save(url, key='invalid-key')
            result = self.client.post('/api/upstream/discover', json={'revision':saved['revision']})
            self.assertFalse(result.json['discovery']['ok'])
            self.assertNotIn(KEY, json.dumps(result.json))
            result = self.client.post('/api/upstream/smoke', json={'revision':saved['revision'], 'model':'test-model'})
            self.assertFalse(result.json['smoke']['ok'])
            self.assertEqual(len(result.json['smoke']['attempts']), 1)
            self.assertEqual(result.json['smoke']['attempts'][0]['http_status'], 401)

    def test_bad_model_and_protocol_rejected(self):
        saved = self.save()
        for data in ({'model':''}, {'model':'x','protocol':'ftp'}, {'model': ['x']}):
            self.assertEqual(self.client.post('/api/upstream/smoke', json={'revision':saved['revision'], **data}).status_code, 400)

    def test_invalid_success_body_and_credential_echo_are_safe(self):
        saved = self.save()
        with patch('upstream.transport', return_value={'ok':True, 'http_status':200, 'latency_ms':1, 'data':{'choices':[]}}):
            result = self.client.post('/api/upstream/smoke', json={'revision':saved['revision'], 'model':'test-model','protocol':'chat'})
            self.assertFalse(result.json['smoke']['ok'])
        with patch('upstream.transport', return_value={'ok':True, 'http_status':200, 'latency_ms':1, 'data':{'choices':[{'message':{'content':'x' * 990 + KEY}}]}}):
            result = self.client.post('/api/upstream/smoke', json={'revision':saved['revision'], 'model':'test-model','protocol':'chat'})
            self.assertNotIn(KEY, json.dumps(result.json))
            self.assertNotIn(KEY[:10], result.json['smoke']['result']['output'])
        with self.app.extensions['ai4m']['db']() as conn:
            self.assertNotIn(KEY, conn.execute('SELECT smoke FROM upstream_config').fetchone()[0])

    def test_edit_during_request_discards_stale_result(self):
        saved = self.save()
        def during_test(*args):
            self.save(revision=saved['revision'])
            return {'ok':False, 'model':'test-model', 'attempts':[]}
        with patch('upstream.smoke', side_effect=during_test):
            result = self.client.post('/api/upstream/smoke', json={'revision':saved['revision'], 'model':'test-model'})
        self.assertEqual(result.status_code, 409)
        self.assertIsNone(self.client.get('/api/upstream').json['smoke'])

    def test_transport_errors_are_sanitized_and_redirects_blocked(self):
        for exc in (TimeoutError(KEY), URLError(KEY), HTTPError('https://example.com',429,KEY,{},None)):
            with self.subTest(exc=type(exc).__name__), patch('upstream.http.build_opener') as opener:
                opener.return_value.open.side_effect = exc
                result = transport('https://example.com/v1/models', KEY, 'openai')
                self.assertFalse(result['ok'])
                self.assertNotIn(KEY, json.dumps(result))
        self.assertIsNone(NoRedirect().redirect_request(None,None,302,'',{},'https://other.example'))


if __name__ == '__main__':
    unittest.main()
