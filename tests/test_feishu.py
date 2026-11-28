import copy
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
from auth_support import authenticated_client
from feishu_bot import HELP, ProjectBot, bot_identity, fetch_progress, main, render_reply, sdk_reply
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1


def event(text='项目进度', mid='om_test', chat_type='p2p', mentions=None, **message_fields):
    return P2ImMessageReceiveV1({'event': {
        'sender': {'sender_type': 'user', 'sender_id': {'open_id': 'ou_student'}},
        'message': {'message_id': mid, 'chat_id': 'oc_lab', 'chat_type': chat_type,
                    'message_type': 'text', 'content': json.dumps({'text': text}),
                    'mentions': mentions or [], **message_fields}}})


class FeishuTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        with patch.dict(os.environ, {'AI4M_ENGINE': 'offline'}):
            self.app = create_app(Path(self.tmp.name) / 'test.db')
        self.client = authenticated_client(self.app)
        env = patch.dict(os.environ, {'AI4M_BOT_ACCESS_KEY': self.app.extensions['access_settings']['ingest_key']})
        env.start()
        self.addCleanup(env.stop)
        self.data = self.client.get('/api/progress').get_json()

    def bot(self, **kwargs):
        bot = ProjectBot(kwargs.pop('fetch', lambda: self.data),
                         kwargs.pop('reply', Mock()), 'ou_bot', **kwargs)
        self.addCleanup(bot.close)
        return bot

    def test_summary_matches_latest_platform_state_without_raw_conversations(self):
        state = self.client.get('/api/state').get_json()
        for project in self.data['projects']:
            for member in project['members']:
                task = next(t for t in state['tasks'] if t['id'] == member['id'])
                self.assertEqual(member['progress'], task['assessment']['progress'])
                self.assertEqual(member['status'], task['assessment']['status'])
                self.assertNotIn('evidence', member)
                self.assertNotIn('criteria', member)
        self.assertNotIn('records', self.data)
        text = render_reply('项目进度', self.data)
        self.assertIn(self.data['projects'][0]['name'], text)
        self.assertIn('平均依据覆盖 0.0%', text)
        self.assertIn('任务完成 0/2', text)
        self.assertIn('离线规则演示', text)
        self.assertIn('Token 消耗不计入进度', text)

    def test_latest_assessment_and_project_assignment_are_read_each_time(self):
        with self.app.extensions['ai4m']['db']() as conn:
            conn.execute("UPDATE allocations SET project_id='p2' WHERE task_id='t1'")
            result = {'status': 'complete', 'progress': 100, 'engine': 'llm'}
            conn.execute('INSERT INTO assessments VALUES (?,?,?,?)', ('new', 't1', json.dumps(result), '2026-11-28T00:00:00+00:00'))
            conn.execute('INSERT OR REPLACE INTO project_assessments VALUES (?,?,?,?)', ('t1','p2',json.dumps(result),'2026-11-28T00:00:00+00:00'))
        updated = self.client.get('/api/progress').get_json()
        self.assertNotIn('林沐', render_reply('项目 p1', updated))
        self.assertIn('林沐｜已完成｜依据覆盖 100%', render_reply('项目 p2', updated))

    def test_project_details_and_open_issues(self):
        name = self.data['projects'][0]['name']
        text = render_reply('项目 ' + name, self.data)
        self.assertIn('林沐', text)
        self.assertIn('陈一诺', text)
        self.assertNotIn('周予安', text)
        self.assertIn('截止', text)
        self.assertIn('最近评估', text)
        self.assertIn(self.data['projects'][1]['issues'][0]['action'], render_reply('待办', self.data))
        self.assertEqual(text, render_reply('p1', self.data))
        self.assertEqual(text, render_reply(name, self.data))
        self.assertIn('未找到', render_reply('不存在的课题', self.data))

    def test_ambiguous_names_empty_projects_and_unassessed_members(self):
        data = copy.deepcopy(self.data)
        data['projects'][0]['name'] = '校园知识库'
        data['projects'][1]['name'] = '校园知识库扩展'
        self.assertIn('找到多个项目', render_reply('项目 校园', data))
        data['projects'][0]['members'][0]['progress'] = None
        text = render_reply('项目 p1', data)
        self.assertIn('已评估 1/2 人', text)
        data['projects'][0]['members'] = []
        self.assertIn('暂无成员', render_reply('项目 p1', data))
        data['projects'] = []
        self.assertIn('暂无项目', render_reply('项目进度', data))

    def test_running_and_truncation_are_explicit(self):
        self.data['running'] = True
        self.assertIn('正在分析新记录', render_reply('项目进度', self.data))
        self.app.extensions['ai4m']['job']['running'] = True
        self.assertTrue(self.client.get('/api/progress').get_json()['running'])
        self.data['projects'] *= 100
        text = render_reply('项目进度', self.data)
        self.assertLessEqual(len(text), 6000)
        self.assertIn('已截断', text)

    def test_private_query_and_duplicate_messages(self):
        bot = self.bot()
        bot.on_message(event()).result(timeout=5)
        self.assertIsNone(bot.on_message(event()))
        bot.reply.assert_called_once()
        self.assertIn(self.data['projects'][0]['name'], bot.reply.call_args.args[1])

    def test_group_only_responds_to_mentions_of_this_bot(self):
        bot = self.bot()
        self.assertIsNone(bot.on_message(event(chat_type='group')))
        other = [{'key': '@_user_1', 'id': {'open_id': 'ou_other'}}]
        self.assertIsNone(bot.on_message(event('@_user_1 项目进度', chat_type='group', mentions=other)))
        own = [{'key': '@_user_1', 'id': {'open_id': 'ou_bot'}}]
        bot.on_message(event('@_user_1 项目 p2', chat_type='group', mentions=own)).result(timeout=5)
        self.assertIn(self.data['projects'][1]['name'], bot.reply.call_args.args[1])
        self.assertNotIn(self.data['projects'][0]['name'], bot.reply.call_args.args[1])

    def test_allowlists_apply_before_data_is_read_and_bot_messages_ignored(self):
        fetch = Mock(return_value=self.data)
        bot = self.bot(fetch=fetch, allowed_chats={'oc_other'})
        self.assertIsNone(bot.on_message(event()))
        bot.allowed_chats = {'oc_lab'}
        bot.allowed_users = {'ou_other'}
        self.assertIsNone(bot.on_message(event()))
        bot.allowed_users = {'ou_student'}
        incoming = event()
        incoming.event.sender.sender_type = 'app'
        self.assertIsNone(bot.on_message(incoming))
        fetch.assert_not_called()
        bot.on_message(event()).result(timeout=5)
        fetch.assert_called_once()

    def test_malformed_and_non_text_messages_are_ignored(self):
        bot = self.bot()
        for fields in ({'content': 'bad json'}, {'content': '[]'}, {'content': '{"text": 42}'},
                       {'message_type': 'image'}, {'content': 'null'}):
            self.assertIsNone(bot.on_message(event(**fields)))
        bot.reply.assert_not_called()

    def test_help_works_without_platform_and_errors_are_sanitized(self):
        fetch = Mock(side_effect=RuntimeError('secret-test-key'))
        bot = self.bot(fetch=fetch)
        bot.on_message(event('帮助')).result(timeout=5)
        fetch.assert_not_called()
        self.assertEqual(bot.reply.call_args.args[1], HELP)
        with self.assertLogs('ai4m.feishu') as logs:
            bot.on_message(event(mid='om_2')).result(timeout=5)
        self.assertIn('暂时无法读取', bot.reply.call_args.args[1])
        self.assertNotIn('secret-test-key', str(logs.output) + str(bot.reply.call_args))

    def test_slow_fetch_does_not_block_event_ack_or_duplicate_work(self):
        gate = threading.Event()
        bot = self.bot(fetch=lambda: (gate.wait(5), self.data)[1])
        future = bot.on_message(event())
        try:
            self.assertFalse(future.done())
            self.assertIsNone(bot.on_message(event()))
        finally:
            gate.set()
        future.result(timeout=5)
        bot.reply.assert_called_once()

    def test_reply_retries_reuse_idempotency_key(self):
        reply = Mock(side_effect=[TimeoutError(), None])
        bot = self.bot(reply=reply)
        with patch('feishu_bot.time.sleep'), self.assertLogs('ai4m.feishu'):
            bot.on_message(event()).result(timeout=5)
        self.assertEqual(reply.call_count, 2)
        self.assertEqual(reply.call_args_list[0], reply.call_args_list[1])

    def test_exhausted_reply_can_be_retried_on_redelivery(self):
        bot = self.bot(reply=Mock(side_effect=TimeoutError()))
        with patch('feishu_bot.time.sleep'), self.assertLogs('ai4m.feishu'):
            bot.on_message(event()).result(timeout=5)
        bot.reply.side_effect = None
        bot.on_message(event()).result(timeout=5)
        self.assertEqual(bot.reply.call_count, 4)

    def test_sdk_reply_uses_original_message_and_text_json(self):
        client = Mock()
        client.im.v1.message.reply.return_value.success.return_value = True
        sdk_reply(client, 'om_source', '项目 "测试"\n进展', 'stable-uuid')
        request = client.im.v1.message.reply.call_args.args[0]
        self.assertEqual(request.paths['message_id'], 'om_source')
        self.assertEqual(request.request_body.uuid, 'stable-uuid')
        self.assertEqual(request.request_body.msg_type, 'text')
        self.assertEqual(json.loads(request.request_body.content)['text'], '项目 "测试"\n进展')
        client.im.v1.message.reply.return_value.success.return_value = False
        with self.assertRaises(RuntimeError):
            sdk_reply(client, 'om_source', 'test', 'stable-uuid')

    def test_identity_uses_sdk_tenant_auth(self):
        client = Mock()
        client.request.return_value.success.return_value = True
        client.request.return_value.raw = SimpleNamespace(content=b'{"bot":{"open_id":"ou_bot"}}')
        self.assertEqual(bot_identity(client), 'ou_bot')
        self.assertEqual(client.request.call_args.args[0].uri, '/open-apis/bot/v3/info')

    def test_http_reader_timeout_and_size_limit(self):
        with patch('feishu_bot.urllib.request.urlopen', return_value=io.BytesIO(json.dumps(self.data).encode())) as send:
            self.assertEqual(fetch_progress('http://127.0.0.1:8765/'), self.data)
            self.assertEqual(send.call_args.args[0].full_url, 'http://127.0.0.1:8765/api/progress')
            self.assertEqual(send.call_args.kwargs['timeout'], 8)
        with patch('feishu_bot.urllib.request.urlopen', return_value=io.BytesIO(b'x' * (2 * 1024 * 1024 + 1))):
            with self.assertRaises(ValueError):
                fetch_progress('http://127.0.0.1:8765')

    def test_sdk_dispatcher_to_real_http_summary_and_reply(self):
        import lark_oapi as lark
        server = make_server('127.0.0.1', 0, self.app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f'http://127.0.0.1:{server.server_port}'
            sent = threading.Event()
            replies = []
            def reply(mid, text, rid):
                replies.append((mid, text, rid))
                sent.set()
            bot = self.bot(fetch=lambda: fetch_progress(base_url), reply=reply)
            handler = lark.EventDispatcherHandler.builder('', '').register_p2_im_message_receive_v1(bot.on_message).build()
            payload = {'schema': '2.0', 'header': {'event_id': 'ev_test', 'event_type': 'im.message.receive_v1'},
                       'event': {'sender': {'sender_type': 'user', 'sender_id': {'open_id': 'ou_student'}},
                                 'message': {'message_id': 'om_sdk', 'chat_id': 'oc_lab', 'chat_type': 'p2p',
                                             'message_type': 'text', 'content': json.dumps({'text': '项目 p1'})}}}
            handler.do_without_validation(json.dumps(payload).encode())
            self.assertTrue(sent.wait(5))
            self.assertEqual(replies[0][0], 'om_sdk')
            self.assertIn(self.data['projects'][0]['name'], replies[0][1])
            with patch.dict(os.environ, {'FEISHU_APP_ID': 'test-app', 'FEISHU_APP_SECRET': 'test-secret',
                                         'AI4M_BOT_BASE_URL': base_url}), patch('sys.argv', ['feishu_bot.py', '--check']), \
                    patch('sys.stdout', new_callable=io.StringIO) as output, patch('feishu_bot.bot_identity') as identity:
                main()
                self.assertIn('本地检查通过', output.getvalue())
                self.assertNotIn('test-secret', output.getvalue())
                identity.assert_not_called()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_missing_credentials_have_actionable_error(self):
        with patch.dict(os.environ, {'FEISHU_APP_ID': '', 'FEISHU_APP_SECRET': ''}), \
                patch('sys.argv', ['feishu_bot.py', '--check']), patch('sys.stderr', new_callable=io.StringIO) as output:
            with self.assertRaises(SystemExit) as caught:
                main()
            self.assertEqual(caught.exception.code, 2)
            self.assertIn('FEISHU_APP_ID', output.getvalue())

    def test_closed_issues_are_not_reported(self):
        with self.app.extensions['ai4m']['db']() as conn:
            conn.execute("UPDATE issues SET status='resolved'")
            for row in conn.execute('SELECT task_id,project_id,result FROM project_assessments').fetchall():
                result = json.loads(row['result'])
                result['issues'] = []
                conn.execute('UPDATE project_assessments SET result=? WHERE task_id=? AND project_id=?',
                             (json.dumps(result), row['task_id'], row['project_id']))
        data = self.client.get('/api/progress').get_json()
        self.assertTrue(all(not p['issues'] for p in data['projects']))
        self.assertIn('当前没有待协调事项', render_reply('待办', data))


if __name__ == '__main__':
    unittest.main()
