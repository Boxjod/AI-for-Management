import base64
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib import request
from unittest.mock import patch

from werkzeug.serving import make_server, WSGIRequestHandler

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import create_app
from auth_support import authenticated_client
from gateway import UsageCapture
from pipeline import normalize_directory
from student_proxy import make_proxy
from student_listener import StudentOnly
from upstream_fixture import KEY,mock_upstream


class Quiet(WSGIRequestHandler):
    def log(self,*args,**kwargs):
        pass


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env=patch.dict(os.environ,{'AI4M_ENGINE':'offline'})
        env.start()
        self.addCleanup(env.stop)
        self.path=Path(self.tmp.name)/'test.db'
        self.app=create_app(self.path)
        self.client=authenticated_client(self.app)
        self.addCleanup(self.idle)

    def idle(self):
        deadline=time.monotonic()+10
        while self.app.extensions['ai4m']['job']['running'] and time.monotonic()<deadline:
            time.sleep(.02)
        self.assertFalse(self.app.extensions['ai4m']['job']['running'])

    def state(self):
        return self.client.get('/api/state').json

    def configure(self,url):
        previous=self.client.get('/api/upstream').json
        response=self.client.post('/api/upstream',json={'base_url':url,'api_key':KEY,'revision':previous.get('revision')})
        self.assertEqual(response.status_code,200,response.json)

    def key(self,sid='t1'):
        value=self.client.post('/api/students/'+sid+'/keys',json={'label':'test'}).json
        return value['api_key'],value['id']

    def join(self,sid='t1',pid='p2',**extra):
        project=next(p for p in self.state()['projects'] if p['id']==pid)
        response=self.client.post('/api/projects',json={**project,'members':project['members']+[{'task_id':sid,'quota':None,'title':'第二项目任务',**extra}]})
        self.assertEqual(response.status_code,200,response.json)

    def rule(self,path,pid='p1',sid='t1',device='',category='project'):
        response=self.client.post('/api/directory-rules',json={'student_id':sid,'project_id':pid,'category':category,'directory':path,'device_id':device})
        self.assertEqual(response.status_code,200,response.json)
        return response.json

    def call(self,key,cwd=None,session='session-a',device='laptop',protocol='chat',stream=False):
        endpoint={'chat':'chat/completions','responses':'responses','anthropic':'messages'}[protocol]
        packed=base64.b64encode(json.dumps({'working_directory':cwd,'session_id':session,'device_id':device}).encode()).decode()
        payload={'model':'test-model','stream':stream}
        payload['input' if protocol=='responses' else 'messages']='hello' if protocol=='responses' else [{'role':'user','content':'hello'}]
        return self.client.post('/v1/'+endpoint,json=payload,headers={'Authorization':'Bearer '+key,'X-AI4M-Metadata':packed})

    def test_students_multiple_projects_and_unlimited_defaults(self):
        created=self.client.post('/api/students',json={'name':'测试学生','username':'test.student','role':'研究开发'}).json
        sid=created['id']
        self.join(sid,'p1')
        self.join(sid,'p2')
        student=next(s for s in self.state()['students'] if s['id']==sid)
        self.assertEqual(len(student['projects']),2)
        self.assertIsNone(student['warning_quota'])
        self.assertTrue(all(a['quota'] is None for a in student['projects']))
        restarted=authenticated_client(create_app(self.path)).get('/api/state').json
        self.assertEqual(len([a for a in restarted['allocations'] if a['task_id']==sid]),2)
        self.assertEqual(self.client.post('/api/students',json={'name':'Duplicate','username':'test.student'}).status_code,400)

    def test_directory_boundary_longest_prefix_devices_and_missing(self):
        self.join()
        self.rule('D:\\Work\\Project')
        self.rule('d:/work/project/sub','p2')
        self.rule('d:/work/project/sub','p1',device='desktop')
        def check(path,device='laptop'):
            return self.client.post('/api/attribution/preview',json={'student_id':'t1','working_directory':path,'device_id':device}).json
        self.assertEqual(check('D:/WORK/PROJECT/src')['project_id'],'p1')
        self.assertEqual(check('d:/work/project/sub/src')['project_id'],'p2')
        self.assertEqual(check('d:/work/project/sub/src','desktop')['project_id'],'p1')
        self.assertEqual(check('d:/work/project-other')['category'],'exploration')
        self.assertEqual(check(None)['category'],'unassigned')
        self.assertEqual(normalize_directory('/Work/A/../B'),'/Work/B')
        self.assertNotEqual(normalize_directory('/Work/A'),normalize_directory('/work/a'))
        self.assertEqual(self.client.post('/api/directory-rules',json={'student_id':'t1','project_id':'p1','directory':'../relative'}).status_code,400)

    def test_gateway_key_isolation_revocation_and_per_request_accounting(self):
        self.join()
        self.rule('D:/projects/a')
        self.rule('D:/projects/b','p2')
        key,kid=self.key()
        with mock_upstream() as (url,calls):
            self.configure(url)
            for cwd in ('D:/projects/a','D:/projects/b','D:/scratch',None):
                response=self.call(key,cwd)
                self.assertEqual(response.status_code,200,response.json)
            self.idle()
            student=next(s for s in self.state()['students'] if s['id']=='t1')
            self.assertEqual((student['project_tokens'],student['exploration_tokens'],student['unassigned_tokens']),(18,9,9))
            groups=[s for s in self.state()['sessions'] if s['task_id']=='t1' and s['session_id']=='session-a']
            self.assertEqual(len(groups),4)
            self.assertTrue(all(c['headers'].get('Authorization')=='Bearer '+KEY for c in calls))
            self.assertTrue(all('ai4m' not in c['payload'] for c in calls))
            self.assertNotIn(key,json.dumps(self.state()))
            self.assertNotIn(KEY,json.dumps(self.state()))
            with self.app.extensions['ai4m']['db']() as conn:
                self.assertNotEqual(conn.execute('SELECT key_hash FROM student_keys WHERE id=?',(kid,)).fetchone()[0],key)
            self.assertEqual(self.client.post('/api/student-keys/'+kid+'/revoke',json={}).status_code,200)
            self.assertEqual(self.call(key,'D:/projects/a').status_code,401)
            self.assertEqual(len(calls),4)

    def test_streaming_three_protocols_and_missing_usage(self):
        key,_=self.key()
        self.rule('/projects/a')
        for proto in ('chat','responses','anthropic'):
            with self.subTest(proto=proto),mock_upstream(proto,streaming=True) as (url,calls):
                self.configure(url)
                response=self.call(key,'/projects/a',protocol=proto,stream=True)
                self.assertEqual(response.status_code,200)
                self.assertIn(b'[DONE]',response.data)
                self.idle()
                latest=next(r for r in self.state()['records'] if r['source']=='学生网关调用')
                self.assertEqual(latest['tokens'],9)
                self.assertEqual(latest['accounting_status'],'reported')
                self.assertEqual(latest['output_text'],'OK')
        with mock_upstream(include_usage=False) as (url,_):
            self.configure(url)
            self.assertEqual(self.call(key,'/projects/a').status_code,200)
            self.idle()
            self.assertEqual(self.state()['missing_usage_count'],1)

    def test_exploration_stays_out_of_project_progress_and_can_be_corrected(self):
        key,_=self.key()
        with mock_upstream() as (url,_):
            self.configure(url)
            self.assertEqual(self.call(key,'/scratch').status_code,200)
        record=next(r for r in self.state()['records'] if r['source']=='学生网关调用')
        with self.app.extensions['ai4m']['db']() as conn:
            self.assertFalse(conn.execute('SELECT 1 FROM evidence WHERE request_id=?',(record['id'],)).fetchone())
        response=self.client.post('/api/usage/'+record['id']+'/attribute',json={'category':'project','project_id':'p1','reason':'确认属于项目开发'})
        self.assertEqual(response.status_code,200,response.json)
        self.idle()
        with self.app.extensions['ai4m']['db']() as conn:
            self.assertEqual(conn.execute('SELECT s.project_id FROM project_evidence_scope s JOIN evidence e ON e.id=s.evidence_id WHERE e.request_id=?',(record['id'],)).fetchone()[0],'p1')
        state=authenticated_client(create_app(self.path)).get('/api/state').json
        self.assertEqual(next(r for r in state['records'] if r['id']==record['id'])['project_id'],'p1')

    def test_import_with_session_metadata_deduplicates_and_preserves_history(self):
        self.rule('/projects/a')
        record={'type':2,'username':'linmu','request_id':'directory-call','model_name':'m','prompt_tokens':3,'completion_tokens':4,'working_directory':'/projects/a','session_id':'session-1','device_id':'pc'}
        data={'namespace':'collector','records':[record]}
        response=self.client.post('/api/usage/ingest',json=data)
        self.assertEqual(response.status_code,200,response.json)
        self.assertEqual(self.client.post('/api/usage/ingest',json=data).json['duplicates'],1)
        changed={'namespace':'collector','records':[{**record,'working_directory':'/other'}]}
        self.assertEqual(self.client.post('/api/usage/ingest',json=changed).status_code,400)
        self.rule('/projects/a',category='exploration')
        self.assertEqual(self.client.post('/api/usage/ingest',json=data).json['duplicates'],1)
        item=next(r for r in self.state()['records'] if r['request_id']=='directory-call')
        self.assertEqual(item['project_id'],'p1')

    def test_proxy_end_to_end_reports_workspace_and_session(self):
        key,_=self.key()
        cwd=str(Path(self.tmp.name).resolve())
        self.rule(cwd)
        with mock_upstream(streaming=True) as (url,_):
            self.configure(url)
            platform=make_server('127.0.0.1',0,self.app,threaded=True,request_handler=Quiet)
            platform_thread=threading.Thread(target=platform.serve_forever,daemon=True)
            platform_thread.start()
            proxy=make_proxy(f'http://127.0.0.1:{platform.server_port}',key,cwd,'proxy-session','student-pc',0)
            proxy_thread=threading.Thread(target=proxy.serve_forever,daemon=True)
            proxy_thread.start()
            try:
                body=json.dumps({'model':'test-model','messages':[{'role':'user','content':'hello'}],'stream':True}).encode()
                req=request.Request(f'http://127.0.0.1:{proxy.server_port}/v1/chat/completions',data=body,headers={'Content-Type':'application/json'})
                with request.urlopen(req,timeout=10) as response:
                    self.assertIn(b'[DONE]',response.read())
                self.idle()
                deadline=time.monotonic()+3
                while not any(r['session_id']=='proxy-session' for r in self.state()['records']) and time.monotonic()<deadline:
                    time.sleep(.02)
                entry=next(r for r in self.state()['records'] if r['session_id']=='proxy-session')
                self.assertEqual(entry['project_id'],'p1')
                self.assertEqual(entry['device_id'],'student-pc')
                self.assertEqual(entry['working_directory'],normalize_directory(cwd))
            finally:
                proxy.shutdown();proxy.server_close();proxy_thread.join(3)
                platform.shutdown();platform.server_close();platform_thread.join(3)

    def test_cache_tokens_counted_once(self):
        capture=UsageCapture('anthropic')
        capture.feed({'message':{'usage':{'input_tokens':2,'cache_creation_input_tokens':3,'cache_read_input_tokens':5,'output_tokens':0}}},True)
        capture.feed({'usage':{'output_tokens':4}},True)
        capture.feed({'usage':{'output_tokens':4}},True)
        self.assertEqual((capture.prompt,capture.completion),(10,4))

    def test_legacy_single_project_schema_migrates_without_data_loss(self):
        key,kid=self.key()
        before=self.state()
        with self.app.extensions['ai4m']['db']() as conn:
            conn.execute('DROP TRIGGER scope_new_evidence')
            conn.execute('CREATE TABLE allocations_old (task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE, project_id TEXT NOT NULL REFERENCES projects(id), quota INTEGER NOT NULL)')
            conn.execute('INSERT INTO allocations_old SELECT task_id,project_id,quota FROM allocations')
            conn.execute('DROP TABLE allocations')
            conn.execute('ALTER TABLE allocations_old RENAME TO allocations')
        restarted=create_app(self.path)
        state=authenticated_client(restarted).get('/api/state').json
        self.assertEqual(state['usage_totals'],before['usage_totals'])
        self.assertEqual([(p['id'],p['budget']) for p in state['projects']],[(p['id'],p['budget']) for p in before['projects']])
        self.assertEqual(len(state['allocations']),6)
        self.assertTrue(all(a['title'] for a in state['allocations']))
        self.assertEqual(next(s for s in state['students'] if s['id']=='t1')['keys'][0]['id'],kid)

    def test_student_listener_never_exposes_admin_routes(self):
        from werkzeug.test import Client
        from werkzeug.wrappers import Response
        client=Client(StudentOnly(self.app),Response)
        for path in ('/','/api/state','/api/upstream','/api/students','/v1/../api/state'):
            self.assertEqual(client.get(path).status_code,404,path)
        self.assertEqual(client.get('/v1/models').status_code,401)
        key,_=self.key()
        self.configure('https://example.com/v1')
        self.assertEqual(client.get('/v1/models',headers={'Authorization':'Bearer '+key}).status_code,200)

    def test_project_assessment_uses_only_its_own_directory_evidence(self):
        criteria=[{'id':'project-b-c1','title':'第二项目验收','weight':100,'keywords':['第二项目独有成果']}]
        self.join(criteria=criteria)
        self.rule('/a','p1')
        self.rule('/b','p2')
        record={'type':2,'username':'linmu','request_id':'scoped-request','model_name':'m','prompt_tokens':1,'completion_tokens':1,
                'input':'第二项目独有成果已经完成并归档，可以复查。','working_directory':'/b','session_id':'scoped-session'}
        response=self.client.post('/api/usage/ingest',json={'namespace':'scoped','records':[record]})
        self.assertEqual(response.status_code,202,response.json)
        self.idle()
        state=self.state()
        a=next(a for a in state['allocations'] if a['task_id']=='t1' and a['project_id']=='p1')
        b=next(a for a in state['allocations'] if a['task_id']=='t1' and a['project_id']=='p2')
        self.assertEqual(a['assessment']['progress'],0)
        self.assertEqual(b['assessment']['progress'],0)
        evidence=next(t for t in state['tasks'] if t['id']=='t1')['evidence'][-1]
        review={'task_id':'t1','project_id':'p2','criterion_id':'project-b-c1','evidence_id':evidence['id'],
                'decision':'accept','reason':'已核对第二项目独有成果与原始交付记录','record_ref':'scoped-original'}
        self.assertEqual(self.client.post('/api/review',json={**review,'project_id':'p1','criterion_id':'t1-c1'}).status_code,400)
        response=self.client.post('/api/review',json=review)
        self.assertEqual(response.status_code,202,response.json)
        refreshed=self.state()['allocations']
        self.assertEqual(next(a for a in refreshed if a['task_id']=='t1' and a['project_id']=='p1')['assessment']['progress'],0)
        self.assertEqual(next(a for a in refreshed if a['task_id']=='t1' and a['project_id']=='p2')['assessment']['progress'],100)
        result=self.client.get('/api/progress').json
        project_b=next(p for p in result['projects'] if p['id']=='p2')
        self.assertEqual(next(m for m in project_b['members'] if m['id']=='t1')['progress'],100)

    def test_restart_does_not_attach_old_assessment_to_new_project(self):
        state=self.state()
        p1=next(p for p in state['projects'] if p['id']=='p1')
        original=next(a for a in p1['members'] if a['task_id']=='t1')
        self.client.post('/api/projects',json={**p1,'members':[a for a in p1['members'] if a['task_id']!='t1']})
        self.join(criteria=original['criteria'],title=original['title'])
        restarted=authenticated_client(create_app(self.path)).get('/api/state').json
        member=next(a for a in restarted['allocations'] if a['task_id']=='t1' and a['project_id']=='p2')
        self.assertIsNone(member['assessment'])


if __name__=='__main__':
    unittest.main()
