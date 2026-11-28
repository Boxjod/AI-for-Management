import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

from werkzeug.security import generate_password_hash

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
from portal import install_portal


class PortalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.password_hash = generate_password_hash('pmpmpm')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        config = root / 'auth.json'
        config.write_text(json.dumps({'username': 'pm', 'password_hash': self.password_hash,
                                     'session_secret': 'test-session-secret', 'secure_cookie': False}))
        self.app = create_app(root / 'workspace.db', simulation=True, simulation_background=False)
        install_portal(self.app, config)
        self.client = self.app.test_client()

    def tearDown(self):
        self.app.extensions['simulation'].close()
        self.temp.cleanup()

    def token(self):
        html = self.client.get('/login').get_data(as_text=True)
        return re.search(r'name="csrf_token" value="([^"]+)"', html)[1]

    def login(self, password='pmpmpm', username='pm'):
        return self.client.post('/login', data={'username': username, 'password': password,
                                               'csrf_token': self.token()})

    def test_public_home_and_login_do_not_expose_workspace_or_credentials(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('登录工作台', response.get_data(as_text=True))
        self.assertNotIn('WWW-Authenticate', response.headers)
        self.assertNotIn('pmpmpm', response.get_data(as_text=True))
        for path in ['/style.css', '/portal.css']:
            with self.client.get(path) as asset:
                self.assertEqual(asset.status_code, 200)
        self.assertEqual(self.client.get('/workspace').headers['Location'], '/login')
        self.assertEqual(self.client.get('/index.html').headers['Location'], '/login')
        for path in ['/api/state', '/api/upstream', '/api/report/slides', '/api/progress']:
            self.assertEqual(self.client.get(path).status_code, 401, path)
        self.assertEqual(self.client.post('/api/upstream', json={}).status_code, 401)

    def test_login_and_logout_protect_data_and_rotate_csrf(self):
        original = self.token()
        response = self.login()
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers['Location'], '/workspace')
        self.assertIn('HttpOnly', response.headers['Set-Cookie'])
        self.assertIn('SameSite=Lax', response.headers['Set-Cookie'])
        self.assertEqual(self.client.get('/api/state').status_code, 200)
        self.assertEqual(self.client.get('/index.html').headers['Location'], '/workspace')
        page = self.client.get('/workspace').get_data(as_text=True)
        self.assertIn('退出登录', page)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page)[1]
        self.assertNotEqual(token, original)
        self.assertEqual(self.client.post('/logout', data={'csrf_token': original}).status_code, 400)
        self.assertEqual(self.client.get('/api/state').status_code, 200)
        self.assertEqual(self.client.post('/logout', data={'csrf_token': token}).status_code, 303)
        self.assertEqual(self.client.get('/api/state').status_code, 401)

    def test_invalid_credentials_csrf_and_cross_origin_are_rejected(self):
        self.assertEqual(self.client.post('/login', data={'username': 'pm', 'password': 'pmpmpm'}).status_code, 400)
        self.assertEqual(self.login(password='incorrect').status_code, 401)
        self.assertEqual(self.login(username='other').status_code, 401)
        self.assertEqual(self.client.get('/api/state').status_code, 401)
        self.assertEqual(self.client.post('/login', data={'username': 'pm', 'password': 'pmpmpm',
            'csrf_token': self.token()}, headers={'Origin': 'https://evil.example'}).status_code, 403)

    def test_repeated_password_attempts_are_limited(self):
        for _ in range(8):
            self.assertEqual(self.login(password='incorrect').status_code, 401)
        self.assertEqual(self.login().status_code, 429)
        self.assertEqual(self.client.get('/api/state').status_code, 401)

    def test_production_cookie_is_secure_and_missing_config_fails_closed(self):
        self.app.config['SESSION_COOKIE_SECURE'] = True
        response = self.client.get('/login', base_url='https://pm.box2ai.com')
        self.assertIn('Secure', response.headers['Set-Cookie'])
        with self.assertRaises(FileNotFoundError):
            install_portal(self.app, Path(self.temp.name)/'missing.json')


if __name__ == '__main__':
    unittest.main()
