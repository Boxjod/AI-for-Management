import copy
import io
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
from engine import ModelFailure, assess, build_assessment, call_model, validate_model_output
from seed import PROJECTS, LEGACY_PROJECT_NAMES, LEGACY_TASK_TITLES


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'AI4M_ENGINE': 'offline'})
        self.env.start()
        data = Path(__file__).resolve().parents[1] / 'data'
        data.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=data)
        self.path = Path(self.tmp.name) / 'test.db'
        self.app = create_app(self.path)
        self.client = self.app.test_client()
        self.login(self.client)

    def login(self, client):
        key = json.loads(self.path.with_suffix('.access.json').read_text(encoding='utf-8'))['accounts']['mentor']
        response = client.post('/api/login', json={'username': 'mentor', 'password': key})
        self.assertEqual(response.status_code, 200)
        return client

    def tearDown(self):
        self.idle()
        self.env.stop()
        self.tmp.cleanup()

    def state(self):
        return self.client.get('/api/state').get_json()

    def task(self, task_id):
        return next(t for t in self.state()['tasks'] if t['id'] == task_id)

    def idle(self):
        deadline = time.monotonic() + 5
        while self.app.extensions['ai4m']['job']['running'] and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertFalse(self.app.extensions['ai4m']['job']['running'])

    def payload(self):
        return dict(task_id='t2', title='完整售后风控验收成果',
                    content='风险案例覆盖重复索赔与金额越界，整理了100条记录。异常分支已验证，证据不足申请均转人工处理。误判分析和版本号v1.0已归档，可供核查。',
                    source='测试提交', reported_progress=100, blocker='', request_id='test-request-001')

    def test_seed_has_expected_branches_and_weights(self):
        self.assertEqual([p['name'] for p in self.state()['projects']], [p[1] for p in PROJECTS])
        tasks = {t['id']: t for t in self.state()['tasks']}
        self.assertTrue(all(task['assessment']['progress'] == 0 for task in tasks.values()))
        self.assertEqual(tasks['t3']['assessment']['status'], 'blocked')
        self.assertEqual(tasks['t6']['assessment']['status'], 'pending')
        self.assertIn('overdue', [item['kind'] for item in tasks['t5']['assessment']['issues']])
        self.assertTrue(all(sum(c['weight'] for c in t['criteria']) == 100 for t in tasks.values()))

    def test_legacy_topics_migrate_without_resetting_user_data(self):
        self.client.post('/api/usage/ingest', json={'namespace': 'real-log', 'records': [
            dict(type=2, request_id='kept', username='linmu', model_name='test', prompt_tokens=12, completion_tokens=8)]})
        evidence_id = self.task('t2')['evidence'][0]['id']
        self.client.post('/api/review', json=dict(task_id='t2', criterion_id='t2-c1', decision='accept',
            reason='旧验收标准下的人工复核', evidence_id=evidence_id,record_ref='legacy-record'))
        self.idle()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute('DELETE FROM workspace_meta WHERE key="project_topics_v2"')
            for pid, name in LEGACY_PROJECT_NAMES.items():
                conn.execute('UPDATE projects SET name=?,description="legacy" WHERE id=?', (name, pid))
            for tid, title in LEGACY_TASK_TITLES.items():
                conn.execute('UPDATE tasks SET title=? WHERE id=?', (title, tid))
            conn.execute('UPDATE projects SET budget=555000 WHERE id="p1"')
            conn.execute('UPDATE allocations SET quota=123000 WHERE task_id="t1"')
            conn.execute('UPDATE projects SET name="自定义项目" WHERE id="p3"')
            conn.execute('UPDATE tasks SET title="自定义任务" WHERE id="t6"')
            conn.execute('UPDATE evidence SET content="旧虚构成果" WHERE task_id="t1"')
        before = self.state()
        upgraded = self.login(create_app(self.path).test_client())
        after = upgraded.get('/api/state').get_json()
        self.assertEqual(after['projects'][0]['name'], PROJECTS[0][1])
        self.assertEqual(after['projects'][0]['budget'], 555000)
        self.assertEqual(after['projects'][2]['name'], '自定义项目')
        fields = ('task_id','project_id','quota','used')
        self.assertEqual([[a[k] for k in fields] for a in after['allocations']], [[a[k] for k in fields] for a in before['allocations']])
        self.assertEqual(after['usage'], before['usage'])
        tasks = {t['id']: t for t in after['tasks']}
        self.assertEqual(tasks['t6']['title'], '自定义任务')
        self.assertEqual(tasks['t1']['assessment']['progress'], 0)
        self.assertEqual(tasks['t2']['assessment']['progress'], 0)
        self.assertEqual(tasks['t2']['evidence'][0]['id'], evidence_id)
        self.assertIn(PROJECTS[0][1], upgraded.get('/api/report/slides').get_data(as_text=True))
        restarted = self.login(create_app(self.path).test_client()).get('/api/state').get_json()
        self.assertEqual(restarted['tasks'], after['tasks'])

    def test_submission_closes_gap_and_persists_and_exports(self):
        response = self.client.post('/api/evidence', json=self.payload())
        self.assertEqual(response.status_code, 202)
        self.idle()
        task = self.task('t2')
        self.assertEqual(task['assessment']['progress'], 0)
        for criterion in task['criteria']:
            approval = dict(task_id='t2', criterion_id=criterion['id'], decision='accept',
                            evidence_id=response.get_json()['evidence_id'], record_ref='内置材料的原始记录',
                            reason='演示中已按验收标准逐项核对原始材料')
            self.assertEqual(self.client.post('/api/review', json=approval).status_code, 202)
        task = self.task('t2')
        self.assertEqual(task['assessment']['progress'], 100)
        self.assertEqual(task['assessment']['status'], 'complete')
        issues = [i for i in self.state()['issues'] if i['task_id'] == 't2']
        self.assertTrue(all(i['status'] == 'resolved' for i in issues))
        result = self.client.get('/api/report').get_json()['markdown']
        self.assertIn(response.get_json()['evidence_id'], result)
        restarted = self.login(create_app(self.path).test_client()).get('/api/state').get_json()
        self.assertEqual(next(t for t in restarted['tasks'] if t['id'] == 't2')['assessment']['progress'], 100)

    def test_duplicate_is_idempotent_and_request_id_collision_rejected(self):
        payload = self.payload()
        self.client.post('/api/evidence', json=payload)
        self.idle()
        response = self.client.post('/api/evidence', json=payload)
        self.assertTrue(response.get_json()['duplicate'])
        payload['request_id'] = 'a-new-request-id'
        self.assertTrue(self.client.post('/api/evidence', json=payload).get_json()['duplicate'])
        self.assertEqual(len(self.task('t2')['evidence']), 2)
        payload['request_id'] = 'test-request-001'
        payload['content'] += '发生变化'
        self.assertEqual(self.client.post('/api/evidence', json=payload).status_code, 400)

    def test_validation_rejects_empty_unknown_and_out_of_range(self):
        for fields in [{'content': ''}, {'task_id': 'unknown'}, {'reported_progress': 101}, {'reported_progress': True}, {'source': None}]:
            with self.subTest(fields=fields):
                response = self.client.post('/api/evidence', json={**self.payload(), **fields})
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.post('/api/run', json={}, headers={'Origin': 'https://other.example'}).status_code, 403)

    def test_token_import_does_not_change_progress_and_deduplicates(self):
        record = {'username': 'chenyinuo', 'request_id': 'stable-request-01', 'type': 2,
                  'model_name': 'test-model', 'prompt_tokens': 100000, 'completion_tokens': 200000}
        payload = {'namespace': 'test-platform', 'records': [record]}
        self.assertEqual(self.client.post('/api/usage/import', json=payload).get_json()['accepted'], 1)
        self.assertEqual(self.client.post('/api/usage/import', json=payload).get_json()['duplicates'], 1)
        task = self.task('t2')
        self.assertEqual(task['tokens'], 300000)
        self.assertEqual(task['assessment']['progress'], 0)
        bad = {**record, 'request_id': 'another', 'username': 'unknown'}
        before = self.state()['usage']
        self.assertEqual(self.client.post('/api/usage/import', json={**payload, 'records': [{**record, 'request_id': 'new'}, bad]}).status_code, 400)
        self.assertEqual(before, self.state()['usage'])

    def test_review_requires_evidence_and_revocation_targets_original_version(self):
        task = self.task('t2')
        payload = dict(task_id='t2', criterion_id='t2-c1', decision='accept',
                       reason='导师已检查原始材料并确认通过', evidence_id='', record_ref='导师查看的清洗记录')
        self.assertEqual(self.client.post('/api/review', json=payload).status_code, 400)
        payload['evidence_id'] = task['evidence'][0]['id']
        self.assertEqual(self.client.post('/api/review', json=payload).status_code, 202)
        self.idle()
        self.assertEqual(self.task('t2')['assessment']['progress'], 30)
        update = self.payload()
        update['content'] = '重新提交说明：现在仍在整理材料，没有可供验收的实验数据或成果摘录，需要继续补充。'
        self.client.post('/api/evidence', json=update)
        self.idle()
        self.assertEqual(self.task('t2')['assessment']['progress'], 30)
        self.assertEqual(self.client.post('/api/review', json={**payload, 'decision': 'reject',
                         'reason': '重新核对原始记录后收回本版本的验收'}).status_code, 202)
        self.assertEqual(self.task('t2')['assessment']['progress'], 0)

    def test_model_failure_is_visible_and_conservative(self):
        task = self.task('t4')
        with patch.dict(os.environ, {'AI4M_ENGINE': 'llm', 'AI4M_API_KEY': ''}):
            result = assess(task, task['evidence'])
        self.assertEqual(result['status'], 'review')
        self.assertEqual(result['progress'], 0)
        self.assertEqual(result['fallback'], '模型配置不完整')
        self.assertIn('model_unavailable', [i['kind'] for i in result['issues']])

    def model_rows(self):
        task = self.task('t4')
        evidence = task['evidence'][0]
        raw = {'criteria': [{'criterion_id': c['id'], 'status': 'pass', 'evidence_id': evidence['id'],
                              'quote': evidence['content'], 'confidence': .9, 'reason': '符合验收标准'} for c in task['criteria']]}
        return task, raw

    def test_model_citations_and_low_confidence_are_guarded(self):
        task, raw = self.model_rows()
        result = validate_model_output(raw, task, task['evidence'])
        self.assertTrue(all(c['status'] == 'pass' for c in result))
        raw['criteria'][0]['quote'] = '这是原始资料中不存在的一段伪造引文'
        raw['criteria'][1]['confidence'] = .4
        result = validate_model_output(raw, task, task['evidence'])
        self.assertEqual([c['status'] for c in result], ['conflict', 'conflict', 'pass'])
        self.assertIsNone(result[0]['evidence_id'])
        raw['criteria'].pop()
        with self.assertRaises(ModelFailure):
            validate_model_output(raw, task, task['evidence'])

    def test_llm_recommendations_without_verification_do_not_add_progress(self):
        task, raw = self.model_rows()
        suggestions = validate_model_output(raw, task, task['evidence'])
        result = build_assessment(task, task['evidence'], {}, suggestions, 'llm')
        self.assertEqual(result['engine'], 'llm')
        self.assertEqual(result['progress'], 0)
        self.assertTrue(all(item['status'] == 'pending' for item in result['criteria']))

    def test_model_http_adapter_sends_evidence_and_parses_structured_output(self):
        task, raw = self.model_rows()
        response = io.BytesIO(json.dumps({'choices': [{'message': {'content': json.dumps(raw)}}]}).encode())
        with patch.dict(os.environ, {'AI4M_BASE_URL': 'https://gateway.example/v1', 'AI4M_API_KEY': 'test-only-key', 'AI4M_MODEL': 'test-model'}):
            with patch('engine.urllib.request.urlopen', return_value=response) as mock:
                decisions = call_model(task, task['evidence'])
                req = mock.call_args.args[0]
                payload = json.loads(req.data)
                self.assertEqual(req.full_url, 'https://gateway.example/v1/chat/completions')
                self.assertEqual(payload['response_format']['type'], 'json_object')
                sent = json.loads(payload['messages'][1]['content'])
                self.assertNotIn('tokens', sent['task'])
                self.assertNotIn('reported_progress', sent['evidence'][0])
                self.assertEqual(decisions[0]['status'], 'pass')

    def test_model_transport_error_is_sanitized_and_bad_url_is_handled(self):
        task, _ = self.model_rows()
        with patch.dict(os.environ, {'AI4M_BASE_URL': 'https://gateway.example/v1', 'AI4M_API_KEY': 'secret-test-key', 'AI4M_MODEL': 'test-model'}):
            with patch('engine.urllib.request.urlopen', side_effect=TimeoutError('secret-test-key')):
                with self.assertRaises(ModelFailure) as caught:
                    call_model(task, task['evidence'])
                self.assertNotIn('secret-test-key', str(caught.exception))
        with patch.dict(os.environ, {'AI4M_BASE_URL': 'invalid url', 'AI4M_API_KEY': 'test-key', 'AI4M_MODEL': 'test-model'}):
            with self.assertRaises(ModelFailure):
                call_model(task, task['evidence'])

    def test_negation_conflict_cannot_be_counted_as_completion(self):
        task = self.task('t2')
        evidence = copy.deepcopy(task['evidence'])
        evidence[0]['content'] = '风险案例中的重复索赔尚未整理。异常分支的转人工处理尚未验证。误判分析和版本号没有归档。'
        result = assess(task, evidence)
        self.assertEqual(result['progress'], 0)
        self.assertEqual(result['status'], 'review')

    def test_busy_guard_prevents_mutation_and_reset_requires_confirmation(self):
        self.app.extensions['ai4m']['job']['running'] = True
        try:
            self.assertEqual(self.client.post('/api/evidence', json=self.payload()).status_code, 409)
            self.assertEqual(self.client.post('/api/run', json={}).status_code, 409)
        finally:
            self.app.extensions['ai4m']['job']['running'] = False
        self.assertEqual(self.client.post('/api/reset', json={}).status_code, 400)

    def test_automatic_conversation_analysis_and_replay(self):
        payload = json.loads((Path(__file__).resolve().parents[1] / 'static/sample-calls.json').read_text(encoding='utf-8'))
        response = self.client.post('/api/usage/ingest', json=payload)
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.get_json()['extracted'], 2)
        self.idle()
        task = self.task('t2')
        self.assertEqual(task['assessment']['progress'], 0)
        self.assertTrue(all(item['suggestion']['status'] == 'pass' for item in task['assessment']['criteria']))
        self.assertIsNone(task['assessment']['reported_progress'])
        self.assertEqual(task['tokens'], 3500)
        self.assertTrue(task['evidence'][-1]['source'].startswith('Token 日志自动读取'))
        self.assertIn(payload['records'][0]['input'], task['evidence'][-1]['content'])
        self.assertEqual(self.client.post('/api/usage/ingest', json=payload).get_json()['duplicates'], 2)
        self.assertEqual(len(self.task('t2')['evidence']), 2)
        payload['records'][0]['output'] += 'changed'
        self.assertEqual(self.client.post('/api/usage/ingest', json=payload).status_code, 400)

    def test_conversation_batch_rolls_back_and_assistant_claim_is_not_demo_evidence(self):
        record = dict(type=2, request_id='conversation-001', username='suke', model_name='test',
                      prompt_tokens=10, completion_tokens=20, messages=[{'role':'user','content':'请给我一些下一步的建议'}],
                      choices=[{'message':{'content':'音高、能量与语速已提取。时间戳与声学证据已对齐。一致性评测和错误分析已完成。'}}])
        payload = {'namespace':'test','records':[record, {**record, 'request_id':'bad', 'prompt_tokens': True}]}
        before = self.state()['usage_totals']
        self.assertEqual(self.client.post('/api/usage/ingest', json=payload).status_code, 400)
        self.assertEqual(self.state()['usage_totals'], before)
        self.assertEqual(len(self.task('t6')['evidence']), 0)
        payload['records'] = [record]
        self.assertEqual(self.client.post('/api/usage/ingest', json=payload).status_code, 202)
        self.idle()
        self.assertEqual(self.task('t6')['assessment']['progress'], 0)

    def test_project_validation_unassignment_persistence_and_historical_accounting(self):
        project = next(p for p in self.state()['projects'] if p['id']=='p1')
        invalid = {**project, 'budget':1}
        self.assertEqual(self.client.post('/api/projects', json=invalid).status_code, 400)
        project['members'] = [m for m in project['members'] if m['task_id'] != 't2']
        self.assertEqual(self.client.post('/api/projects', json=project).status_code, 200)
        restarted = self.login(create_app(self.path).test_client()).get('/api/state').get_json()
        self.assertFalse(any(a['task_id']=='t2' for a in restarted['allocations']))
        new = dict(name='新研究项目', description='测试', budget=60000, members=[{'task_id':'t2','quota':60000}])
        result = self.client.post('/api/projects', json=new)
        self.assertEqual(result.status_code, 200)
        updated = self.state()
        self.assertEqual(next(p for p in updated['projects'] if p['id']=='p1')['used'], project['used'])
        allocation = next(a for a in updated['allocations'] if a['task_id']=='t2')
        self.assertEqual(allocation['used'], 0)
        self.assertEqual(self.client.post('/api/projects', json={**new, 'name':'参与第二个项目'}).status_code, 200)
        self.assertEqual(len([a for a in self.state()['allocations'] if a['task_id']=='t2']),2)

    def test_standalone_html_report_is_escaped_and_has_download_controls(self):
        from slides import SCRIPT_HASH
        self.client.post('/api/projects', json=dict(name='<script>alert(1)</script>', description='HTML escaping', budget=10, members=[]))
        response = self.client.get('/api/report/slides?download=1')
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment', response.headers['Content-Disposition'])
        self.assertIn('AI4M-meeting.html', response.headers['Content-Disposition'])
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html)
        self.assertNotIn('<script>alert(1)</script>', html)
        self.assertIn('id="next"', html)
        self.assertIn('requestFullscreen', html)
        self.assertIn(SCRIPT_HASH, response.headers['Content-Security-Policy'])
        self.assertIn("frame-ancestors 'self'", response.headers['Content-Security-Policy'])

    def test_report_language_and_theme_are_whitelisted(self):
        english = self.client.get('/api/report/slides?lang=en&theme=light').get_data(as_text=True)
        self.assertIn('<html lang="en" data-theme="light">', english)
        self.assertIn('Fullscreen', english)
        self.assertNotIn('全屏放映', english)
        # Unknown values fall back to Chinese / dark instead of being echoed into the page.
        fallback = self.client.get('/api/report/slides?lang=<x>&theme="dim"').get_data(as_text=True)
        self.assertIn('<html lang="zh-CN" data-theme="dark">', fallback)
        self.assertNotIn('<x>', fallback)

    def test_activity_counts_recorded_entries_and_respects_student_scope(self):
        activity = self.state()['activity']
        self.assertEqual(activity['days'], 182)
        self.assertEqual(activity['by_task'], {})
        payload = json.loads((Path(__file__).resolve().parents[1] / 'static/sample-calls.json').read_text(encoding='utf-8'))
        self.assertEqual(self.client.post('/api/usage/ingest', json=payload).status_code, 202)
        self.idle()
        activity = self.state()['activity']
        self.assertEqual(set(activity['by_task']), {'t1', 't2'})
        self.assertEqual(activity['by_task']['t2'][activity['end']], 2)
        student = self.app.test_client()
        password = json.loads(self.path.with_suffix('.access.json').read_text(encoding='utf-8'))['accounts']['chenyinuo']
        self.assertEqual(student.post('/api/login', json={'username': 'chenyinuo', 'password': password}).status_code, 200)
        scoped = student.get('/api/state').get_json()['activity']['by_task']
        self.assertEqual(scoped, {'t2': activity['by_task']['t2']})
        self.assertEqual(self.client.post('/api/reset', json={'confirmation': 'RESET_DEMO'}).status_code, 200)
        self.idle()
        self.assertEqual(self.state()['activity']['by_task'], {})


if __name__ == '__main__':
    unittest.main(verbosity=2)
