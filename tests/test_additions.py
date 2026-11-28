import json
import os
import secrets
import tempfile
import time
import unittest
from pathlib import Path

from app import create_app


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / 'tests' / 'fixtures' / 'verification-calls.json'


class AdditionsTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'data').mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(dir=ROOT / 'data')
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'test.db'
        self.set_env('AI4M_ENGINE', 'offline')
        self.verifier_key = secrets.token_urlsafe(32)
        self.set_env('AI4M_QUALITY_VERIFIER_KEY', self.verifier_key)
        self.set_env('AI4M_QUALITY_DATA_VERSION', 'sample-calls-v1')
        self.app = create_app(self.path)
        # Exercise the original verification rubric independently of course topic migrations.
        with self.app.extensions['ai4m']['db']() as conn:
            criteria = json.loads(conn.execute("SELECT criteria FROM tasks WHERE id='t2'").fetchone()[0])
            criteria[0]['keywords'] = ['去重']
            criteria[1]['keywords'] = ['通过率']
            conn.execute("UPDATE tasks SET criteria=? WHERE id='t2'", (json.dumps(criteria),))
            conn.execute("UPDATE allocations SET criteria=? WHERE task_id='t2'", (json.dumps(criteria),))
            conn.execute("UPDATE projects SET name='数据清洗',description='数据质量验证' WHERE id='p1'")
        self.mentor = self.app.test_client()
        self.student = self.app.test_client()
        self.admin = self.app.test_client()

    def set_env(self, key, value):
        previous = os.environ.get(key)
        if previous is None:
            self.addCleanup(os.environ.pop, key, None)
        else:
            self.addCleanup(os.environ.__setitem__, key, previous)
        os.environ[key] = value

    def login(self, client, username):
        access_path = self.path.with_suffix('.access.json')
        if not access_path.exists():
            self.fail('启动后应生成独立的本地访问账号')
        password = json.loads(access_path.read_text(encoding='utf-8'))['accounts'][username]
        response = client.post('/api/login', json={'username': username, 'password': password})
        self.assertEqual(response.status_code, 200)

    def state(self, client=None):
        return (client or self.mentor).get('/api/state').get_json()

    def task(self, task_id='t2'):
        return next(task for task in self.state()['tasks'] if task['id'] == task_id)

    def idle(self):
        deadline = time.monotonic() + 5
        while self.state()['job']['running'] and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertFalse(self.state()['job']['running'])

    def sample(self):
        return json.loads(SAMPLE.read_text(encoding='utf-8'))

    def test_student_report_keeps_confirmed_progress_until_mentor_checks_original(self):
        self.login(self.mentor, 'mentor')
        self.login(self.student, 'chenyinuo')
        sample = self.sample()
        call = sample['records'][0]
        cleaning = next(part for part in call['input'].split('。') if '去重' in part)
        report = next(part for part in call['input'].split('。') if '通过率' in part)
        sample['records'] = [{**call, 'input': cleaning}]
        self.assertEqual(self.mentor.post('/api/usage/ingest', json=sample).status_code, 202)
        self.idle()
        clean_material = self.task()['evidence'][-1]['id']
        approval = dict(task_id='t2', criterion_id='t2-c1', decision='accept', evidence_id=clean_material,
                        reason='查阅演示调用的原始清洗记录', record_ref=call['request_id'])
        self.assertEqual(self.mentor.post('/api/review', json=approval).status_code, 202)
        self.idle()
        self.assertEqual(self.task()['assessment']['progress'], 30)

        payload = dict(task_id='t2', criterion_id='t2-c2', title='质量报告', content=report,
                       source='组员提交的报告摘录', request_id='quality-pending-review')
        response = self.student.post('/api/evidence', json=payload)
        self.assertEqual(response.status_code, 202)
        self.idle()
        item = self.task()['assessment']['criteria'][1]
        self.assertEqual(item['status'], 'pending')
        self.assertEqual(item['suggestion']['status'], 'pass')
        self.assertEqual(self.task()['assessment']['progress'], 30)
        self.assertEqual(next(i['status'] for i in self.state()['issues'] if i['kind'] == 'missing:t2-c2'), 'open')

        review = dict(task_id='t2', criterion_id='t2-c2', decision='accept',
                      evidence_id=response.get_json()['evidence_id'], reason='已对照原始运行记录确认通过率')
        self.assertEqual(self.mentor.post('/api/review', json=review).status_code, 400)
        self.assertEqual(self.mentor.post('/api/review', json={**review, 'record_ref': call['request_id']}).status_code, 202)
        self.idle()
        self.assertEqual(self.task()['assessment']['progress'], 70)
        self.assertEqual(next(i['status'] for i in self.state()['issues'] if i['kind'] == 'missing:t2-c2'), 'resolved')

        payload.update(request_id='quality-report-revision', content=report + '。补充说明见组会记录。')
        self.assertEqual(self.student.post('/api/evidence', json=payload).status_code, 202)
        self.idle()
        assessment = self.task()['assessment']
        self.assertEqual(assessment['progress'], 70)
        self.assertEqual(assessment['criteria'][1]['evidence_id'], review['evidence_id'])
        self.assertIsNotNone(assessment['criteria'][1]['pending_evidence_id'])

    def test_independent_run_compares_report_with_actual_counts(self):
        self.login(self.mentor, 'mentor')
        self.login(self.student, 'chenyinuo')
        records = self.sample()['records']
        passed = sum(bool(row['request_id'] and row['input']) for row in records)
        rate = f'{100 * passed / len(records):.1f}%'
        report = next(part for part in records[0]['input'].split('。') if '通过率' in part)
        declared_rate = report.split('通过率为', 1)[1].split('%', 1)[0]
        source = 'sample-calls-fields-check'
        payload = dict(task_id='t2', criterion_id='t2-c2', title='质量报告', content=report,
                       source=source, quality_rate=declared_rate, request_id='quality-compare-source')
        response = self.student.post('/api/evidence', json=payload)
        self.assertEqual(response.status_code, 202)
        self.idle()
        result = dict(run_id=source, evidence_id=response.get_json()['evidence_id'], task_id='t2',
                      data_version='sample-calls-v1', passed=passed, total=len(records))
        path = '/api/quality-runs'
        self.assertEqual(self.student.post(path, json=result).status_code, 403)
        key = {'Authorization': 'Bearer ' + self.verifier_key}
        check = self.app.test_client().post(path, json=result, headers=key)
        self.assertEqual(check.status_code, 200)
        self.assertFalse(check.get_json()['verified'])
        self.assertEqual(self.task()['assessment']['progress'], 0)
        self.assertIn('不一致', self.task()['assessment']['criteria'][1]['reason'])

        payload.update(content=f'根据项目样例核对调用字段，质量报告记录字段校验通过率为{rate}。',
                       quality_rate=rate.removesuffix('%'), request_id='quality-corrected-report')
        corrected = self.student.post('/api/evidence', json=payload).get_json()['evidence_id']
        self.idle()
        request = {**result, 'evidence_id': corrected}
        verifier = self.app.test_client()
        self.assertTrue(verifier.post(path, json=request, headers=key).get_json()['verified'])
        self.assertTrue(verifier.post(path, json=request, headers=key).get_json()['duplicate'])
        self.assertEqual(self.task()['assessment']['progress'], 40)
        self.assertEqual(self.task()['assessment']['criteria'][1]['record_ref'], source)

    def test_report_target_only_creates_pending_for_its_criterion(self):
        self.login(self.mentor, 'mentor')
        self.login(self.student, 'chenyinuo')
        call = self.sample()['records'][0]
        response = self.student.post('/api/evidence', json=dict(
            task_id='t2', criterion_id='t2-c2', title='质量报告', content=call['input'],
            source=call['request_id'], request_id='quality-targeted-report'))
        self.assertEqual(response.status_code, 202)
        self.idle()
        self.assertEqual([row['status'] for row in self.task()['assessment']['criteria']],
                         ['missing', 'pending', 'missing'])

    def test_student_cannot_save_mentor_review(self):
        self.assertEqual(self.student.get('/api/state').status_code, 401)
        self.login(self.mentor, 'mentor')
        self.login(self.student, 'chenyinuo')
        task = self.task()
        payload = dict(task_id='t2', criterion_id='t2-c1', decision='reject',
                       reason='导师核对材料后确认缺少依据', evidence_id=task['evidence'][0]['id'])
        self.assertEqual(self.student.post('/api/review', json=payload).status_code, 403)
        self.assertEqual(self.task()['run_id'], task['run_id'])
        self.assertEqual([t['id'] for t in self.state(self.student)['tasks']], ['t2'])
        self.assertIn('access_denied', [e['tool'] for e in self.state()['events']])
        self.assertEqual(self.mentor.post('/api/review', json=payload).status_code, 202)
        self.idle()
        self.assertEqual(self.task()['assessment']['criteria'][0]['reviewer'], 'mentor')

    def test_assistant_history_cannot_close_quality_item(self):
        self.login(self.mentor, 'mentor')
        self.login(self.student, 'chenyinuo')
        sample = self.sample()
        call = sample['records'][0]
        report = next(part for part in call['input'].split('。') if '通过率' in part)
        cleaning = next(part for part in call['input'].split('。') if '去重' in part)
        call['messages'] = [{'role': 'assistant', 'content': report}, {'role': 'user', 'content': cleaning}]
        sample['records'] = [call]
        self.assertEqual(self.mentor.post('/api/usage/ingest', json=sample).status_code, 202)
        self.idle()
        self.assertEqual(self.task()['assessment']['progress'], 0)
        self.assertEqual(self.task()['assessment']['criteria'][1]['suggestion']['status'], 'missing')
        self.assertEqual(next(i['status'] for i in self.state()['issues'] if i['kind'] == 'missing:t2-c2'), 'open')
        payload = dict(task_id='t2', title='质量报告', content=report, source='实验质量报告原文',
                       request_id='quality-report-sample')
        result = self.student.post('/api/evidence', json=payload)
        self.assertEqual(result.status_code, 202)
        self.idle()
        self.assertEqual(self.task()['assessment']['progress'], 0)
        self.assertEqual(self.task()['assessment']['criteria'][1]['suggestion']['quote'], report)
        self.assertEqual(next(i['status'] for i in self.state()['issues'] if i['kind'] == 'missing:t2-c2'), 'open')

    def test_invalid_import_names_row_and_rolls_back(self):
        self.login(self.mentor, 'mentor')
        sample = self.sample()
        sample['records'][1].pop('username')
        before = self.state()['usage_totals']
        response = self.mentor.post('/api/usage/ingest', json=sample)
        self.assertEqual(response.status_code, 400)
        self.assertIn('第 2 条', response.get_json()['error'])
        self.assertIn('username', response.get_json()['error'])
        self.assertEqual(self.state()['usage_totals'], before)
        sample['records'][1] = {**self.sample()['records'][1], 'messages': [{'role': [], 'content': '格式有误'}]}
        response = self.mentor.post('/api/usage/ingest', json=sample)
        self.assertEqual(response.status_code, 400)
        self.assertIn('第 2 条', response.get_json()['error'])
        self.assertEqual(self.state()['usage_totals'], before)

    def test_only_assistant_text_does_not_replace_reviewed_material_version(self):
        self.login(self.mentor, 'mentor')
        task = self.task()
        payload = dict(task_id='t2', criterion_id='t2-c1', decision='accept',
                       reason='导师已对照清洗记录确认通过', record_ref='演示清洗记录', evidence_id=task['evidence'][0]['id'])
        self.assertEqual(self.mentor.post('/api/review', json=payload).status_code, 202)
        self.idle()
        sample = self.sample()
        call = sample['records'][0]
        call.pop('input')
        sample['records'] = [call]
        run_id = self.task()['run_id']
        self.assertEqual(self.mentor.post('/api/usage/ingest', json=sample).status_code, 200)
        self.idle()
        self.assertEqual(self.task()['run_id'], run_id)
        self.assertEqual(self.task()['assessment']['progress'], 30)
        self.assertTrue(self.task()['assessment']['criteria'][0]['human_review'])

    def test_model_failure_keeps_assessment_and_retries(self):
        self.login(self.mentor, 'mentor')
        task = self.task('t4')
        approval = dict(task_id='t4', criterion_id='t4-c1', decision='accept', evidence_id=task['evidence'][0]['id'],
                        reason='核对内置交互原型材料的原始记录', record_ref='交互原型演示记录')
        self.assertEqual(self.mentor.post('/api/review', json=approval).status_code, 202)
        before = self.task('t4')
        self.set_env('AI4M_ENGINE', 'llm')
        self.set_env('AI4M_API_KEY', '')
        self.assertEqual(self.mentor.post('/api/run', json={'task_id': 't4'}).status_code, 202)
        self.idle()
        failure = self.task('t4')
        self.assertEqual(failure['run_id'], before['run_id'])
        self.assertEqual(failure['assessment']['progress'], 35)
        self.assertIn('配置', failure['assessment_error']['message'])
        self.assertEqual(self.mentor.post('/api/review', json={**approval, 'criterion_id': 't4-c2',
                              'record_ref': '流程测试演示记录'}).status_code, 202)
        self.assertEqual(self.task('t4')['assessment']['progress'], 75)
        self.set_env('AI4M_ENGINE', 'offline')
        self.mentor.post('/api/run', json={'task_id': 't4'})
        self.idle()
        self.assertIsNone(self.task('t4')['assessment_error'])

    def test_meeting_preview_requires_confirmation_and_records_delivery(self):
        self.login(self.mentor, 'mentor')
        self.login(self.student, 'chenyinuo')
        preview = self.mentor.post('/api/meetings/draft', json={'notes': '陈一诺 2026-12-04 前复查 10 条异常数据，提交复查表。'})
        self.assertEqual(preview.status_code, 200)
        item = preview.get_json()['items'][0]
        self.assertEqual((item['task_id'], item['due']), ('t2', '2026-12-04'))
        self.assertEqual(self.state()['meeting_actions'], [])
        response = self.mentor.post('/api/meeting-actions', json=item)
        self.assertEqual(response.status_code, 201)
        action_id = response.get_json()['id']
        response = self.student.post(f'/api/meeting-actions/{action_id}/complete', json={'result': '已提交异常数据复查表'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.state()['meeting_actions'][0]['status'], 'completed')

    def test_resource_request_closes_after_student_confirmation(self):
        self.login(self.student, 'zhouyuan')
        self.login(self.mentor, 'mentor')
        self.login(self.admin, 'admin')
        task = self.task('t3')
        result = self.student.post('/api/resource-requests', json={'task_id': 't3', 'description': task['evidence'][0]['blocker']})
        self.assertEqual(result.status_code, 201)
        path = '/api/resource-requests/' + result.get_json()['id']
        self.assertEqual(self.student.post(path + '/assign', json={}).status_code, 403)
        self.assertEqual(self.mentor.post(path + '/assign', json={}).status_code, 200)
        self.assertEqual(self.admin.post(path + '/offer', json={'availability': '周一 14:00 至 16:00'}).status_code, 200)
        self.assertEqual(self.student.post(path + '/confirm', json={}).status_code, 200)
        self.assertEqual(self.state()['resource_requests'][0]['status'], 'resolved')

    def test_quota_approval_checks_capacity_and_cannot_be_applied_twice(self):
        self.login(self.student, 'chenyinuo')
        self.login(self.mentor, 'mentor')
        request = self.student.post('/api/quota-requests', json={'task_id': 't2', 'amount': 5000, 'reason': '跑完数据清洗评测'})
        self.assertEqual(request.status_code, 201)
        path = '/api/quota-requests/' + request.get_json()['id']
        decision = {'decision': 'approve', 'reason': '核对用途后同意补发'}
        self.assertEqual(self.student.post(path, json=decision).status_code, 403)
        project = next(p for p in self.state()['projects'] if p['id'] == 'p1')
        self.assertEqual(self.mentor.post('/api/projects', json={**project, 'budget': 203000}).status_code, 200)
        rejected = self.mentor.post(path, json=decision)
        self.assertEqual(rejected.status_code, 409)
        self.assertIn('3,000', rejected.get_json()['error'])
        current = next(p for p in self.state()['projects'] if p['id'] == 'p1')
        self.assertEqual(self.mentor.post('/api/projects', json={**current, 'budget': project['budget']}).status_code, 200)
        before_approval = next(p for p in self.state()['projects'] if p['id'] == 'p1')
        self.assertEqual(self.mentor.post(path, json=decision).status_code, 200)
        self.assertEqual(self.mentor.post(path, json=decision).status_code, 200)
        self.assertEqual(next(a['quota'] for a in self.state()['allocations'] if a['task_id'] == 't2'), 105000)
        self.assertEqual(self.mentor.post('/api/projects', json=before_approval).status_code, 409)

    def test_repetition_warning_and_manual_submission_both_work_after_many_calls(self):
        self.login(self.mentor, 'mentor')
        self.login(self.student, 'chenyinuo')
        sample = self.sample()
        call = sample['records'][0]
        sample['records'] = [{**call, 'request_id': f'{call["request_id"]}-{n}', 'created_at': 1795832400 + n}
                             for n in range(50)]
        self.assertEqual(self.mentor.post('/api/usage/ingest', json=sample).status_code, 202)
        self.idle()
        alerts = self.state()['usage_alerts']
        self.assertEqual([a['kind'] for a in alerts], ['repeat'])
        report = next(part for part in call['input'].split('。') if '通过率' in part)
        payload = dict(task_id='t2', title='质量报告', content=report, source='实验质量报告原文',
                       request_id='quality-report-after-calls')
        self.assertEqual(self.student.post('/api/evidence', json=payload).status_code, 202)
        self.idle()
        self.assertEqual(self.mentor.post('/api/usage/ingest', json=sample).get_json()['duplicates'], 50)
        self.assertEqual(len(self.state()['usage_alerts']), 1)
        alert = alerts[0]['id']
        self.assertEqual(self.mentor.post(f'/api/usage-alerts/{alert}', json={
            'decision': 'normal', 'reason': '已确认原调用来自一次批量评测'}).status_code, 200)
        sample['records'] = [{**row, 'request_id': row['request_id'] + '-next', 'created_at': row['created_at'] + 3600}
                             for row in sample['records']]
        self.assertEqual(self.mentor.post('/api/usage/ingest', json=sample).status_code, 202)
        self.idle()
        self.assertEqual([item['status'] for item in self.state()['usage_alerts']], ['open', 'normal'])

    def test_experiment_usage_and_alerts_persist_after_reimport(self):
        self.login(self.student, 'chenyinuo')
        self.login(self.mentor, 'mentor')
        plan = self.student.post('/api/experiments', json={'task_id': 't2', 'title': '数据清洗评测', 'budget': 3000, 'expected_calls': 1})
        self.assertEqual(plan.status_code, 201)
        sample = self.sample()
        sample['records'] = [sample['records'][0]]
        self.assertEqual(self.mentor.post('/api/usage/ingest', json=sample).status_code, 202)
        self.idle()
        sample['records'][0]['experiment_id'] = plan.get_json()['id']
        response = self.mentor.post('/api/usage/ingest', json=sample).get_json()
        self.assertEqual((response['accepted'], response['duplicates']), (0, 1))
        self.assertEqual(self.state()['experiments'][0]['used'], 3500)
        self.assertEqual(self.mentor.post('/api/usage/ingest', json=sample).get_json()['duplicates'], 1)
        alerts = self.state()['usage_alerts']
        self.assertEqual([a['kind'] for a in alerts], ['experiment_budget'])
        verdict = self.mentor.post('/api/usage-alerts/' + alerts[0]['id'], json={'decision': 'normal', 'reason': '已查明来自计划中的数据清洗评测'})
        self.assertEqual(verdict.status_code, 200)
        self.assertEqual(self.state()['usage_alerts'][0]['status'], 'normal')

    def test_usage_purpose_review_uses_member_input(self):
        self.login(self.mentor, 'mentor')
        sample = self.sample()
        call = sample['records'][0]
        request = '请为这家网店写一段新品推广广告。'
        sample['records'] = [{**call, 'request_id': f'{call["request_id"]}-assistant-{n}',
                              'messages': [{'role': 'assistant', 'content': request}]} for n in range(3)]
        self.assertEqual(self.mentor.post('/api/usage/ingest', json=sample).status_code, 200)
        self.assertEqual(self.state()['usage_alerts'], [])
        sample['records'] = [{**row, 'request_id': row['request_id'] + '-member',
                              'messages': [{'role': 'user', 'content': request}]} for row in sample['records']]
        self.assertEqual(self.mentor.post('/api/usage/ingest', json=sample).status_code, 202)
        self.idle()
        alerts = self.state()['usage_alerts']
        self.assertEqual([item['kind'] for item in alerts], ['purpose'])
        self.assertEqual(len(alerts[0]['records']), 3)


if __name__ == '__main__':
    unittest.main()
