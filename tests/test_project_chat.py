import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
from auth_support import authenticated_client
from project_chat import ChatFailure, project_context
from upstream_fixture import KEY, mock_upstream


def fixture_answer(payload):
    if 'contents' in payload:
        text = payload['contents'][-1]['parts'][0]['text']
    elif 'input' in payload:
        text = payload['input'][-1]['content'] if isinstance(payload['input'], list) else payload['input']
    else:
        text = payload['messages'][-1]['content']
    if not text.startswith('{'):
        return 'OK'
    query = json.loads(text)
    source = query['current_project']['sources'][0]
    return json.dumps({'answer': '这是项目资料中的回答。[S1]', 'citations':[{'source_id':source['id'], 'quote':source['text'][:80]}]},ensure_ascii=False)


class ProjectChatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {'AI4M_ENGINE':'offline'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.path = Path(self.tmp.name) / 'test.db'
        self.app = create_app(self.path)
        self.client = authenticated_client(self.app)

    def ask(self, question='总结项目进度', project='p1', mode='progress', rid='request-one'):
        return self.client.post('/api/projects/'+project+'/chat',json={'question':question,'mode':mode,'request_id':rid})

    def configure(self, url, protocol='chat', revision=None):
        saved = self.client.post('/api/upstream',json={'base_url':url,'api_key':KEY,'revision':revision}).json
        result = self.client.post('/api/upstream/smoke',json={'revision':saved['revision'],'model':'test-model','protocol':protocol})
        self.assertTrue(result.json['smoke']['ok'], result.json)
        return saved['revision']

    def test_local_progress_citations_persistence_and_dedup(self):
        response = self.ask()
        self.assertEqual(response.status_code,200)
        turn = response.json['turn']
        self.assertEqual(turn['engine'],'local')
        self.assertIn('林沐',turn['answer'])
        self.assertNotIn('周予安',turn['answer'])
        self.assertIn('0%',turn['answer'])
        self.assertTrue(turn['citations'])
        self.assertTrue(all(c['quote'] in c['text'] for c in turn['citations']))
        self.assertTrue(self.ask().json['duplicate'])
        self.assertEqual(self.ask('不同的问题').status_code,400)
        client = authenticated_client(create_app(self.path))
        self.assertEqual(len(client.get('/api/projects/p1/chat').json['turns']),1)
        self.assertEqual(client.get('/api/projects/p2/chat').json['turns'],[])
        self.assertEqual(client.get('/api/projects/p1/chat?mode=discussion').json['turns'],[])

    def test_local_budget_blockers_and_empty_project(self):
        self.assertIn('90,500',self.ask('Token 额度剩余多少？').json['turn']['answer'].replace('90500','90,500'))
        result = self.ask('谁有阻塞？',project='p2').json['turn']['answer']
        self.assertIn('授权语音样本',result)
        pid = self.client.post('/api/projects',json={'name':'空项目','budget':0,'members':[]}).json['id']
        self.assertIn('尚未分配成员',self.ask(project=pid).json['turn']['answer'])
        result = self.ask(mode='discussion',rid='discussion-one').json['turn']['answer']
        self.assertIn('自由问答与连续语义追问需要',result)

    def test_bad_inputs_and_unknown_projects(self):
        self.assertEqual(self.ask(question=' ').status_code,400)
        self.assertEqual(self.ask(question='a'*2001).status_code,400)
        self.assertEqual(self.ask(mode='other').status_code,400)
        self.assertEqual(self.ask(project='unknown').status_code,400)
        self.assertEqual(self.ask(rid='../x').status_code,400)

    def test_real_http_all_protocols_and_same_project_history(self):
        revision = None
        for protocol in ('chat','responses','anthropic','gemini'):
            with self.subTest(protocol=protocol), mock_upstream(protocol,responder=fixture_answer) as (url,calls):
                revision = self.configure(url,protocol,revision)
                turn = self.ask(mode='discussion',rid='request-'+protocol).json['turn']
                self.assertEqual(turn['status'],'complete',turn)
                self.assertEqual(turn['engine'],'llm')
                self.assertEqual(turn['citations'][0]['id'],'S1')
                self.assertNotIn(KEY,json.dumps(turn))
                sent = calls[-1]['payload']
                self.assertNotIn('周予安',json.dumps(sent,ensure_ascii=False))
                self.assertIn('current_project',json.dumps(sent))
                self.assertEqual(self.client.get('/api/projects/p1/chat?mode=discussion').json['engine'],'llm')
        self.assertEqual(len(self.client.get('/api/projects/p1/chat?mode=discussion').json['turns']),4)
        self.assertGreater(len(sent['contents']),1)

    def test_bad_citations_fail_visibly_then_retry_same_turn(self):
        with mock_upstream(responder=lambda p: 'OK' if p['messages'][-1]['content']=='Reply with only OK.' else json.dumps({'answer':'编造的进度[S999]','citations':[{'source_id':'S999','quote':'不存在的依据'}]})) as (url,calls):
            self.configure(url)
            turn = self.ask().json['turn']
            self.assertEqual(turn['status'],'error')
            self.assertIsNone(turn['answer'])
            self.assertIn('引用校验',turn['error'])
            with patch('project_chat.model_answer',return_value=('重试成功',[])):
                retry = self.ask().json['turn']
            self.assertEqual(retry['id'],turn['id'])
            self.assertEqual(retry['status'],'complete')

    def test_reassignment_keeps_original_evidence_in_original_project(self):
        projects = {p['id']:p for p in self.client.get('/api/state').json['projects']}
        p1,p2=projects['p1'],projects['p2']
        self.client.post('/api/projects',json={**p1,'members':[m for m in p1['members'] if m['task_id']!='t1']})
        self.client.post('/api/projects',json={**p2,'members':p2['members']+[{'task_id':'t1','quota':10000}]})
        with self.app.extensions['ai4m']['db']() as conn:
            ctx=project_context(conn,'p2','now')
        self.assertNotIn('已整理退赔规则与案例集100条',json.dumps(ctx,ensure_ascii=False))
        moved=next(m for m in ctx['members'] if m['student']=='林沐')
        self.assertEqual(moved['progress'],0)
        with self.app.extensions['ai4m']['db']() as conn:
            original=project_context(conn,'p1','now')
        self.assertIn('已整理退赔规则与案例集100条',json.dumps(original,ensure_ascii=False))

    def test_pending_serializes_same_project_and_stale_request_recovers(self):
        started,release=threading.Event(),threading.Event()
        def wait_answer(*args):
            started.set()
            release.wait(5)
            return 'done',[]
        with patch('project_chat.local_answer',side_effect=wait_answer):
            thread=threading.Thread(target=lambda:authenticated_client(self.app).post('/api/projects/p1/chat',json={'question':'进度','request_id':'concurrent-one'}))
            thread.start()
            try:
                self.assertTrue(started.wait(3))
                self.assertEqual(self.ask(rid='concurrent-two').status_code,409)
            finally:
                release.set()
                thread.join(5)
        with self.app.extensions['ai4m']['db']() as conn:
            conn.execute("UPDATE project_chat_turns SET status='pending',created_at='2020-01-01T00:00:00+00:00'")
        self.assertEqual(self.client.get('/api/projects/p1/chat').json['turns'][0]['status'],'error')

    def test_demo_reset_clears_conversations_and_restores_evidence_scope(self):
        self.ask()
        self.assertEqual(self.client.post('/api/reset',json={'confirmation':'RESET_DEMO'}).status_code,200)
        self.assertEqual(self.client.get('/api/projects/p1/chat').json['turns'],[])
        self.assertIn('0%',self.ask().json['turn']['answer'])


if __name__=='__main__':
    unittest.main()
