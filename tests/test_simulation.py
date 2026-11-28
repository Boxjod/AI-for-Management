import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
from auth_support import authenticated_client
from simulation import DURATION, STUDENTS
from upstream_fixture import KEY, mock_upstream


class SimulationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.seconds = 0
        self.app = create_app(Path(self.tmp.name)/'demo.db', simulation=True,
                              simulation_clock=lambda: self.seconds, simulation_background=False)
        self.sim = self.app.extensions['simulation']
        self.client = authenticated_client(self.app)

    def tearDown(self):
        self.sim.close()
        self.tmp.cleanup()

    def advance(self, seconds):
        self.seconds = seconds
        self.sim.tick()
        return self.client.get('/api/state').get_json()

    def test_thirty_minutes_of_shared_persistent_activity_and_evidence(self):
        with patch('engine.call_model', side_effect=AssertionError('Real model must not be called')):
            first = self.advance(0)
            self.assertEqual(first['usage_totals']['tokens'], 0)
            self.assertTrue(first['simulation']['running'])
            self.assertEqual(len(first['simulation']['students']), 6)
            self.assertTrue(all(t['assessment']['progress']==0 for t in first['tasks']))
            checkpoints = []
            # Full 1,800-second schedule using a controllable monotonic clock.
            for minute in range(1,31):
                state = self.advance(minute*60)
                checkpoints.append(state['usage_totals']['requests'])
                self.assertEqual(state['usage_totals']['requests'], minute*6)
                self.assertEqual(state['simulation']['running'], minute<30)
                self.assertTrue(all(r['source'].startswith('连续模拟') for r in state['records']))
                self.assertEqual(sum(p['used'] for p in state['projects']), state['usage_totals']['tokens'])
                if minute == 10:
                    self.assertTrue(any(0<t['assessment']['progress']<100 for t in state['tasks']))
            self.assertEqual(state['simulation']['duration_seconds'], DURATION)
            self.assertEqual(state['simulation']['completed'], 180)
            self.assertEqual(state['simulation']['failures'], 3)
            self.assertGreater(state['simulation']['tts_characters'], 0)
            self.assertFalse(any(s['online'] for s in state['simulation']['students']))
            tasks = {t['id']:t for t in state['tasks']}
            self.assertEqual([tasks[k]['assessment']['progress'] for k in sorted(tasks)], [100,70,70,100,70,70])
            self.assertTrue(all(t['assessment']['engine']=='offline' for t in tasks.values()))
            for a in state['allocations']:
                self.assertEqual(a['assessment']['progress'], tasks[a['task_id']]['assessment']['progress'])
            with self.app.extensions['ai4m']['db']() as conn:
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM usage').fetchone()[0], 180)
                self.assertEqual(conn.execute('SELECT COUNT(DISTINCT request_id) FROM usage').fetchone()[0], 180)
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM usage WHERE simulation_status="failed" AND tokens=0').fetchone()[0], 3)
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM evidence').fetchone()[0], 180)
            # Extra reads, tabs and clock advances cannot duplicate records after completion.
            another = authenticated_client(self.app).get('/api/state').get_json()
            self.assertEqual(another['simulation']['run_id'], state['simulation']['run_id'])
            self.assertEqual(self.advance(3600)['usage_totals'], state['usage_totals'])
            report = self.client.get('/api/report/slides').get_data(as_text=True)
            self.assertIn('售后', report)
            self.assertIn('100%', report)

    def test_failure_recovery_and_generated_output_do_not_earn_credit(self):
        state = self.advance(170)  # t3's cycle 2 request has failed.
        task = next(t for t in state['tasks'] if t['id']=='t3')
        self.assertEqual(task['assessment']['status'], 'blocked')
        self.assertEqual(task['assessment']['progress'], 0)
        state = self.advance(230)
        task = next(t for t in state['tasks'] if t['id']=='t3')
        self.assertNotEqual(task['assessment']['status'], 'blocked')
        self.assertEqual(task['assessment']['progress'], 0)
        self.assertTrue(any(i['kind']=='blocked' and i['status']=='resolved' for i in state['issues']))
        self.assertEqual(self.advance(300)['simulation']['completed'],30)

    def test_simulation_never_uses_configured_external_provider(self):
        with patch.dict(os.environ, {'AI4M_ENGINE':'llm','AI4M_BASE_URL':'https://provider.invalid/v1',
                                    'AI4M_API_KEY':'fake-test-key','AI4M_MODEL':'test'}), \
                patch('project_chat.model_answer', side_effect=AssertionError('External chat forbidden')):
            self.assertEqual(self.client.get('/v1/models').status_code,409)
            self.assertEqual(self.client.post('/api/reset',json={'confirmation':'RESET_DEMO'}).status_code,409)
            response = self.client.post('/api/projects/p1/chat',json={
                'mode':'progress','question':'当前项目进度如何？','request_id':'simulation-test-chat'})
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.get_json()['turn']['engine'],'local')

    def test_explicit_upstream_probe_works_without_changing_simulated_progress(self):
        before = self.client.get('/api/state').json['usage_totals']
        with mock_upstream('chat') as (url, calls):
            saved = self.client.post('/api/upstream', json={'base_url': url, 'api_key': KEY})
            self.assertEqual(saved.status_code, 200)
            revision = saved.json['revision']
            found = self.client.post('/api/upstream/discover', json={'revision': revision})
            self.assertEqual(found.status_code, 200)
            self.assertTrue(found.json['discovery']['ok'])
            tested = self.client.post('/api/upstream/smoke', json={
                'revision': revision, 'model': 'test-model', 'protocol': 'chat'})
            self.assertEqual(tested.status_code, 200)
            self.assertTrue(tested.json['smoke']['ok'])
            self.assertTrue(any(call['payload'] for call in calls))
        self.assertEqual(self.client.get('/api/state').json['usage_totals'], before)
        self.assertEqual(self.client.get('/v1/models').status_code, 409)

    def test_default_start_uses_fresh_database_and_preserves_real_workspace(self):
        root = Path(self.tmp.name)/'root'
        real = root/'data'/'ai4m.db'
        real.parent.mkdir(parents=True)
        real.write_bytes(b'existing real workspace')
        with patch('app.ROOT',root), patch.dict(os.environ,{'AI4M_SIMULATION':'1'}):
            app = create_app(simulation_background=False)
            app.extensions['simulation'].close()
            self.assertTrue(app.config['SIMULATION'])
            self.assertEqual(Path(app.config['DATABASE']).parent,root/'data'/'simulations')
        self.assertEqual(real.read_bytes(),b'existing real workspace')
        with self.assertRaises(ValueError):
            create_app(real,simulation=True)


if __name__ == '__main__':
    unittest.main()
