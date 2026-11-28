import io
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import create_app
from auth_support import authenticated_client
from feishu_approvals import ApprovalWorker, quota_card, sdk_send_card
from operations import classify_upstream
from scripts.ops_backup import backup
from scripts.ops_watchdog import Watchdog
from student_listener import StudentOnly
from upstream_fixture import KEY, mock_upstream


class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env=patch.dict(os.environ,{'AI4M_ENGINE':'offline','AI4M_APPROVAL_BRIDGE_TOKEN':'synthetic-bridge-test-token-1234567890',
                                      'FEISHU_APPROVER_OPEN_IDS':'ou_teacher','FEISHU_APPROVAL_CHAT_ID':'oc_test'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.path=Path(self.tmp.name)/'operations.db'
        self.app=create_app(self.path,simulation=False)
        self.client=authenticated_client(self.app)
        self.login(self.client)
        self.db=self.app.extensions['ai4m']['db']
        self.key=self.client.post('/api/students/t1/keys',json={'label':'operations'}).json['api_key']
        self.headers={'Authorization':'Bearer '+self.key}

    def login(self,client,username='mentor',app=None):
        settings=(app or self.app).extensions.get('access_settings')
        if settings:
            response=client.post('/api/login',json={'username':username,'password':settings['accounts'][username]})
            self.assertEqual(response.status_code,200,response.json)

    def submit(self,**extra):
        return self.client.post('/v1/student/quota-requests',json={'amount':500,'reason':'训练数据验证追加用量','project_id':'p1','client_id':'test-one',**extra},headers=self.headers)

    def decide(self,rid,decision='approved'):
        return self.client.post('/api/operations/requests/'+rid+'/decide',json={'decision':decision,'note':'已核实科研需要'})

    def bridge(self,**data):
        return self.client.post('/v1/internal/operations',json=data,headers={'Authorization':'Bearer '+os.environ['AI4M_APPROVAL_BRIDGE_TOKEN']})

    def overview(self):
        response=self.client.get('/api/operations')
        self.assertEqual(response.status_code,200,response.json)
        return response.json

    def test_student_identity_idempotency_and_budget(self):
        before=self.client.get('/api/state').json
        project=next(p for p in before['projects'] if p['id']=='p1')
        quota=next(a for a in before['allocations'] if a['task_id']=='t1' and a['project_id']=='p1')['quota']
        response=self.submit()
        self.assertEqual(response.status_code,201,response.json)
        rid=response.json['request']['id']
        self.assertEqual(self.submit().json['request']['id'],rid)
        self.assertEqual(self.submit(amount=501).status_code,400)
        self.assertEqual(self.submit(client_id='other',project_id='p2').status_code,400)
        self.assertEqual(self.client.post('/v1/student/quota-requests',json={}).status_code,401)
        decision=self.decide(rid)
        self.assertEqual(decision.status_code,200,decision.json)
        self.assertEqual(self.decide(rid).status_code,200)
        self.assertEqual(self.decide(rid,'rejected').status_code,400)
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT budget FROM projects WHERE id='p1'").fetchone()[0],project['budget']+500)
            self.assertEqual(conn.execute("SELECT quota FROM allocations WHERE task_id='t1' AND project_id='p1'").fetchone()[0],quota+500)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM operations_audit WHERE target_id=? AND action='approved'",(rid,)).fetchone()[0],1)
        key2=self.client.post('/api/students/t2/keys',json={}).json['api_key']
        own=self.client.get('/v1/student/quota-requests',headers={'Authorization':'Bearer '+key2}).json
        self.assertEqual(own['requests'],[])

    def test_concurrent_decisions_and_restart_preserve_one_effect(self):
        rid=self.submit().json['request']['id']
        with self.db() as conn:
            budget=conn.execute("SELECT budget FROM projects WHERE id='p1'").fetchone()[0]
        def approve(_):
            with authenticated_client(self.app) as client:
                self.login(client)
                return client.post('/api/operations/requests/'+rid+'/decide',json={'decision':'approved','note':'审核'}).status_code
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(approve,range(4))),[200]*4)
        app=create_app(self.path,simulation=False)
        client=authenticated_client(app)
        self.login(client,app=app)
        data=client.get('/api/operations').json
        self.assertEqual(data['requests'][0]['status'],'approved')
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT budget FROM projects WHERE id='p1'").fetchone()[0],budget+500)

    def test_unlimited_and_membership_revalidation(self):
        with self.db() as conn:
            conn.execute("UPDATE allocations SET quota=NULL WHERE task_id='t1'")
            conn.execute("INSERT INTO student_settings(task_id,warning_quota) VALUES('t1',NULL) ON CONFLICT(task_id) DO UPDATE SET warning_quota=NULL")
        rid=self.submit().json['request']['id']
        self.assertEqual(self.decide(rid).status_code,200)
        personal=self.submit(client_id='personal',project_id=None).json['request']['id']
        self.assertEqual(self.decide(personal).status_code,200)
        with self.db() as conn:
            self.assertIsNone(conn.execute("SELECT warning_quota FROM student_settings WHERE task_id='t1'").fetchone()[0])
            self.assertIsNone(conn.execute("SELECT quota FROM allocations WHERE task_id='t1' AND project_id='p1'").fetchone()[0])
        rid=self.submit(client_id='removed').json['request']['id']
        with self.db() as conn:
            conn.execute("DELETE FROM allocations WHERE task_id='t1' AND project_id='p1'")
        self.assertEqual(self.decide(rid).status_code,400)
        self.assertEqual(self.decide(rid,'rejected').status_code,200)

    def test_bridge_reviewer_and_student_listener_isolation(self):
        rid=self.submit().json['request']['id']
        self.assertEqual(self.client.post('/v1/internal/operations',json={'action':'claim'}).status_code,403)
        self.assertEqual(self.bridge(action='decide',actor='ou_intruder',request_id=rid,decision='approved').status_code,403)
        self.assertEqual(self.bridge(action='decide',actor='ou_teacher',request_id=rid,decision='approved').status_code,200)
        from werkzeug.test import Client
        client=Client(StudentOnly(self.app))
        with client.get('/student.html') as response:
            self.assertEqual(response.status_code,200)
        self.assertEqual(client.get('/v1/student/quota-requests',headers=self.headers).status_code,200)
        self.assertEqual(client.post('/v1/internal/operations').status_code,404)
        self.assertEqual(client.get('/api/operations').status_code,404)
        self.assertEqual(client.get('/v1/health').status_code,404)

    def test_outbox_retry_lease_and_fallback(self):
        rid=self.submit().json['request']['id']
        first=self.bridge(action='claim').json['item']
        self.assertEqual(first['request_id'],rid)
        self.assertIsNone(self.bridge(action='claim').json['item'])
        self.bridge(action='delivery',id=first['id'],lease='stale',ok=True,message_id='ignored')
        for attempt in range(5):
            if attempt:
                with self.db() as conn:
                    conn.execute('UPDATE operations_outbox SET next_at=0')
                first=self.bridge(action='claim').json['item']
            result=self.bridge(action='delivery',id=first['id'],lease=first['lease'],ok=False)
            self.assertEqual(result.status_code,200,result.json)
        state=self.overview()
        self.assertEqual(state['requests'][0]['delivery_status'],'failed')
        self.assertIn('notification',[i['kind'] for i in state['incidents']])
        self.assertEqual(self.client.post('/api/operations/outbox/'+rid+'/retry',json={}).status_code,200)
        next_item=self.bridge(action='claim').json['item']
        self.assertEqual(next_item['id'],first['id'])
        self.bridge(action='delivery',id=next_item['id'],lease=next_item['lease'],ok=True,message_id='om_delivered')
        self.assertEqual(self.overview()['requests'][0]['delivery_status'],'sent')
        self.assertEqual(self.decide(rid).status_code,200)

    def configure(self,url):
        revision=self.client.get('/api/upstream').json.get('revision')
        result=self.client.post('/api/upstream',json={'base_url':url,'api_key':KEY,'revision':revision})
        self.assertEqual(result.status_code,200,result.json)

    def call(self,stream=False):
        return self.client.post('/v1/chat/completions',json={'model':'test-model','messages':[{'role':'user','content':'hello'}],'stream':stream},headers=self.headers)

    def test_gateway_failure_classification_no_secret_and_pause(self):
        self.configure('http://127.0.0.1:9999')
        for code,body,kind in [(429,{'error':{'code':'insufficient_quota','message':KEY}},'upstream_balance'),(429,{},'rate_limit'),(503,{},'upstream_down'),(401,{},'upstream_auth')]:
            failure=HTTPError('http://localhost',code,'error',{},io.BytesIO(json.dumps(body).encode()))
            with patch('gateway.http.build_opener') as opener:
                opener.return_value.open.side_effect=failure
                response=self.call()
                self.assertEqual(response.json['error']['code'],kind)
                self.assertEqual(opener.return_value.open.call_count,1)
        with patch('gateway.http.build_opener') as opener:
            opener.return_value.open.side_effect=URLError('timeout '+KEY)
            response=self.call()
            self.assertEqual(response.status_code,502)
        data=self.overview()
        self.assertEqual(len(data['journal']),2)
        self.assertNotIn(KEY,json.dumps(data))
        self.assertNotIn(self.key,json.dumps(data))
        self.client.post('/api/operations/gateway',json={'paused':True,'note':'检查上游'})
        with patch('gateway.http.build_opener') as opener:
            self.assertEqual(self.call().status_code,503)
            opener.assert_not_called()
        self.client.post('/api/operations/gateway',json={'paused':False,'note':'冒烟测试通过'})
        self.assertFalse(self.overview()['paused'])

    def test_actual_gateway_missing_usage_slow_and_stream(self):
        with mock_upstream(include_usage=False) as (url,_):
            self.configure(url)
            self.app.config['GATEWAY_SLOW_SECONDS']=0
            response=self.call()
            self.assertEqual(response.status_code,200,response.json)
        state=self.overview()
        self.assertEqual(len(state['journal']),1)
        self.assertTrue({'accounting','latency'}.issubset({i['kind'] for i in state['incidents']}))
        with mock_upstream(streaming=True) as (url,_):
            self.configure(url)
            response=self.call(stream=True)
            self.assertIn(b'[DONE]',response.data)
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM gateway_journal WHERE status='done'").fetchone()[0],1)

    def test_crash_recovery_manual_handling_and_backup(self):
        ops=self.app.extensions['operations']
        ops['begin']('crashed-request',{'task_id':'t1'},'p1','test-model')
        ops['begin']('active-request',{'task_id':'t1'},'p1','test-model')
        with self.db() as conn:
            conn.execute('UPDATE gateway_journal SET heartbeat=0 WHERE id=?',('crashed-request',))
        restarted_app=create_app(self.path,simulation=False)
        restarted=authenticated_client(restarted_app)
        self.login(restarted,app=restarted_app)
        data=restarted.get('/api/operations').json
        self.assertEqual([j['id'] for j in data['journal']],['crashed-request'])
        incident=next(i for i in data['incidents'] if i['kind']=='platform_down')
        result=self.client.post('/api/operations/incidents/'+incident['id'],json={'owner':'值班老师','status':'resolved','note':'核查供应商账单后恢复，冒烟测试通过'})
        self.assertEqual(result.status_code,200,result.json)
        self.assertEqual(self.client.post('/api/operations/journal/crashed-request/reconcile',json={'note':'供应商确认此调用未计费'}).status_code,200)
        self.assertEqual(self.overview()['journal'],[])
        target=backup(self.path,Path(self.tmp.name)/'backups')
        with sqlite3.connect(target) as conn:
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertEqual(conn.execute("SELECT status FROM gateway_journal WHERE id='crashed-request'").fetchone()[0],'reconciled')

    def test_role_protection_for_operations(self):
        if not self.app.extensions.get('access_settings'):
            from flask import g
            with self.app.test_request_context('/api/operations'):
                g.actor={'username':'student','role':'student'}
                self.assertEqual(self.app.view_functions['overview']()[1],403)
            return
        with self.db() as conn:
            username=conn.execute("SELECT username FROM tasks WHERE id='t1'").fetchone()[0]
        client=authenticated_client(self.app)
        self.login(client,username)
        self.assertEqual(client.get('/api/operations').status_code,403)
        self.assertEqual(client.post('/api/operations/gateway',json={'paused':True,'note':'deny'}).status_code,403)
        self.login(client,'admin')
        self.assertEqual(client.get('/api/operations').status_code,200)
        self.assertEqual(client.post('/api/operations/gateway',json={'paused':True,'note':'管理员处置故障'}).status_code,200)


class CardAndMonitorTests(unittest.TestCase):
    def test_sdk_card_send_uses_stable_uuid(self):
        item={'id':'stable-delivery-id','request_id':'quota-test','student':'同学','project_name':'项目','amount':500,'reason':'实验','chat_id':'oc_test'}
        client=Mock()
        client.im.v1.message.create.return_value.success.return_value=True
        client.im.v1.message.create.return_value.data.message_id='om_test'
        self.assertEqual(sdk_send_card(client,item),'om_test')
        req=client.im.v1.message.create.call_args.args[0]
        self.assertEqual(req.request_body.uuid,item['id'])
        self.assertEqual(req.request_body.receive_id,'oc_test')
        self.assertEqual(req.request_body.msg_type,'interactive')
        card=json.loads(req.request_body.content)
        self.assertEqual(card['elements'][-1]['actions'][0]['value']['request_id'],'quota-test')

    def test_cards_use_plain_text_and_operator_authority(self):
        item={'id':'delivery','request_id':'quota-test','student':'测试同学','project_name':'研究项目','amount':500,'reason':'<at id=all>审批','created_at':'now','lease':'lease','chat_id':'chat'}
        card=quota_card(item)
        self.assertEqual(card['elements'][0]['text']['tag'],'plain_text')
        call=Mock(return_value={'request':{'id':'quota-test',**item,'status':'approved','decided_at':'now'}})
        worker=ApprovalWorker(call,Mock(),{'ou_teacher'})
        def event(actor):
            return SimpleNamespace(event=SimpleNamespace(operator=SimpleNamespace(open_id=actor),action=SimpleNamespace(value={'request_id':'quota-test','decision':'approved','actor':'ou_teacher'})))
        self.assertEqual(worker.callback(event('intruder')).toast.type,'error')
        call.assert_not_called()
        self.assertEqual(worker.callback(event('ou_teacher')).toast.type,'success')
        self.assertEqual(call.call_args.args[0]['actor'],'ou_teacher')
        call.side_effect=TimeoutError()
        self.assertEqual(worker.callback(event('ou_teacher')).toast.type,'error')

    def test_worker_records_failed_delivery(self):
        item={'id':'id','lease':'lease'}
        call=Mock(side_effect=[{'item':item},{'ok':True}])
        worker=ApprovalWorker(call,Mock(side_effect=RuntimeError('unavailable')),set())
        worker.once()
        self.assertEqual(call.call_args.args[0],{'action':'delivery','id':'id','lease':'lease','ok':False})

    def test_watchdog_preserves_outage_until_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'watchdog.json'
            monitor=Watchdog('http://127.0.0.1:8765','synthetic-test',path)
            with patch('scripts.ops_watchdog.request.build_opener') as opener:
                opener.return_value.open.side_effect=URLError('down')
                self.assertFalse(monitor.tick())
            monitor=Watchdog('http://127.0.0.1:8765','synthetic-test',path)
            self.assertTrue(monitor.state['down_since'])
            with patch('scripts.ops_watchdog.request.build_opener') as opener,patch('scripts.ops_watchdog.bridge_call') as bridge:
                opener.return_value.open.return_value.__enter__.return_value.read.return_value=b'{"ok":true}'
                bridge.side_effect=TimeoutError()
                self.assertTrue(monitor.tick())
                self.assertTrue(monitor.state['down_since'])
                bridge.side_effect=None
                self.assertTrue(monitor.tick())
                self.assertIsNone(monitor.state['down_since'])
                self.assertIn('outage',[c.args[2]['action'] for c in bridge.call_args_list])

    def test_unknown_429_is_not_balance_failure(self):
        self.assertEqual(classify_upstream(429,{'error':'insufficient balance'}),'rate_limit')
        self.assertEqual(classify_upstream(402,{}),'upstream_balance')


if __name__=='__main__':
    unittest.main()
