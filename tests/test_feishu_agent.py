import copy
import io
import json
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from feishu_agent import AgentFailure, ResearchAgent, ResearchTools, model_step
from feishu_bot import ProjectBot
from upstream import transport

CONFIG = {'model': 'test-model', 'protocol': 'responses', 'base_url': 'https://example.test/v1', 'api_key': 'test-secret'}
LIVE = {'running': False, 'server_time': '2026-11-28T03:00:00+00:00', 'projects': [
    {'id': 'p1', 'name': '售后课题', 'description': '实验', 'budget': 100, 'used': 10,
     'members': [{'id': 't1', 'student': '林沐', 'status': 'active', 'progress': 70, 'engine': 'offline',
                  'title': '判定任务', 'due': '2026-12-01', 'assessed_at': '2026-11-28T03:00:00+00:00'}],
     'issues': [{'task_id': 't1', 'title': '等待联调', 'action': '协调沙箱接口'}]}]}


def plan_member(config, messages):
    last = json.loads(messages[-1]['content'])
    if 'tool_results' not in last:
        return {'tool_calls': [{'name': 'get_member_progress', 'arguments': {'member_id': 't1', 'data_source': 'demo'}}]}
    sid = last['tool_results'][0]['id']
    return {'answer': f'林沐仍需等待沙箱订单接口开放。[{sid}]',
            'citations': [{'source_id': sid, 'quote': '等待沙箱订单接口开放'}]}


def incoming(question, mid='m1', chat='c1', user='u1', thread=None):
    return SimpleNamespace(event=SimpleNamespace(
        sender=SimpleNamespace(sender_type='user', sender_id=SimpleNamespace(open_id=user)),
        message=SimpleNamespace(message_id=mid, chat_id=chat, chat_type='p2p', thread_id=thread,
                                message_type='text', content=json.dumps({'text': question}), mentions=[])))


class FeishuAgentTests(unittest.TestCase):
    def agent(self, step=plan_member):
        return ResearchAgent(lambda: copy.deepcopy(LIVE), configure=lambda: dict(CONFIG), step=step)

    def test_model_plans_tools_and_demo_answer_is_labelled(self):
        result = self.agent().run('按模拟数据看看林沐还差哪些工作', 'teacher')
        self.assertEqual(result['engine'], 'llm')
        self.assertEqual([t['name'] for t in result['tools']], ['list_projects', 'get_member_progress'])
        self.assertTrue(result['answer'].startswith('【模拟演示'))
        self.assertIn('沙箱订单接口', result['answer'])

    def test_followup_history_is_available_only_in_same_session(self):
        observed = []
        def step(config, messages):
            observed.append(copy.deepcopy(messages))
            return plan_member(config, messages)
        agent = self.agent(step)
        agent.run('按模拟记录看看林沐', 'teacher')
        agent.run('他还差什么？', 'teacher')
        self.assertEqual(observed[2][0]['content'], '按模拟记录看看林沐')
        self.assertIn('沙箱订单接口', observed[2][1]['content'])
        agent.run('看看当前课题', 'another-user')
        self.assertEqual(len(observed[4]), 1)
        self.assertNotIn('按模拟记录看看林沐', observed[4][0]['content'])

    def test_invalid_quotes_and_mismatched_references_rejected(self):
        for answer in (
            {'answer': '完成了[S2]', 'citations': [{'source_id': 'S2', 'quote': '根本不存在的完成证据'}]},
            {'answer': '完成了[S999]', 'citations': []},
            {'answer': '已经全部完成', 'citations': []},
        ):
            with self.subTest(answer=answer):
                agent = self.agent(lambda *args: answer)
                with self.assertRaises(AgentFailure):
                    agent.run('项目完成了吗？', 'user')
                self.assertEqual(agent.sessions['user']['turns'], [])

    def test_ambiguity_can_produce_a_natural_clarifying_question(self):
        agent = self.agent(lambda *args: {'answer': '你指情绪理解，还是粤语 TTS 评测？',
                                         'citations': [], 'needs_clarification': True})
        self.assertIn('还是', agent.reply('那个语音课题呢？', 'u'))

    def test_multiline_quotes_match_literal_tool_text(self):
        def step(config, messages):
            last = json.loads(messages[-1]['content'])
            if 'tool_results' not in last:
                return {'tool_calls': [{'name': 'get_project_progress', 'arguments': {'project_id': 'p1', 'data_source': 'demo'}}]}
            source = last['tool_results'][0]
            quote = '模拟里程碑进度：80%\n\n已验收：规则与案例集、判定智能体、风控异常分支'
            return {'answer': '售后模拟里程碑进度80%。[S2]', 'citations': [{'source_id': 'S2', 'quote': quote}]}
        self.assertIn('80%', self.agent(step).run('模拟售后进展', 'u')['answer'])

    def test_tool_allowlist_and_sources_stay_separate(self):
        tools = ResearchTools(lambda: copy.deepcopy(LIVE))
        self.assertIn('error', tools.invoke('execute_sql', {'sql': 'DELETE FROM tasks'}))
        self.assertIn('error', tools.invoke('get_project_progress', {'project_id': 'p1', 'url': 'https://bad.test'}))
        self.assertIn('error', tools.invoke('get_project_progress', {'project_id': 'p1', 'data_source': 'other'}))
        actual = tools.invoke('get_member_progress', {'member_id': 't1', 'data_source': 'live'})
        demo = tools.invoke('get_member_progress', {'member_id': 't1', 'data_source': 'demo'})
        self.assertEqual(actual['records'][0]['member']['progress'], 70)
        self.assertEqual(demo['data_source'], 'demo')
        self.assertIn('96 / 100', demo['text'])
        self.assertEqual(tools.invoke('get_member_progress', {'member_id': '../private', 'data_source': 'live'})['records'], [])

    def test_demo_remains_queryable_if_web_service_is_unavailable(self):
        agent = ResearchAgent(Mock(side_effect=TimeoutError), configure=lambda: CONFIG, step=plan_member)
        self.assertIn('沙箱订单接口', agent.run('模拟林沐的进展', 'u')['answer'])

    def test_tool_loop_and_history_are_bounded(self):
        agent = self.agent(lambda *args: {'tool_calls': [{'name': 'list_projects', 'arguments': {}}]})
        with self.assertRaises(AgentFailure):
            agent.run('一直查', 'u')
        self.assertEqual(agent.sessions['u']['users'], 0)
        agent = self.agent()
        for n in range(8):
            agent.run(f'看看林沐第{n}次', 'u')
        self.assertEqual(len(agent.sessions['u']['turns']), 6)

    def test_bot_routes_free_text_to_agent_and_separates_user_chat_thread(self):
        query = Mock(return_value='根据记录，林沐仍待联调。')
        fetch, reply = Mock(side_effect=AssertionError('Must use Agent')), Mock()
        bot = ProjectBot(fetch, reply, 'ou_bot', agent=query)
        self.addCleanup(bot.close)
        cases = [('m1', 'c1', 'u1', None), ('m2', 'c1', 'u1', None),
                 ('m3', 'c1', 'u2', None), ('m4', 'c2', 'u1', None), ('m5', 'c1', 'u1', 'thread2')]
        for mid, chat, user, thread in cases:
            bot.on_message(incoming('老师下周应该优先帮谁？', mid, chat, user, thread)).result(timeout=5)
        fetch.assert_not_called()
        scopes = [c.args[1] for c in query.call_args_list]
        self.assertEqual(scopes[0], scopes[1])
        self.assertEqual(len(set(scopes)), 4)
        self.assertNotIn('未找到匹配', reply.call_args.args[1])

    def test_model_failure_is_explicit_and_secrets_are_not_returned(self):
        agent = self.agent(lambda *args: {'answer': '请稍后再问 test-secret', 'citations': [], 'needs_clarification': True})
        self.assertNotIn('test-secret', agent.reply('您好', 'u'))
        agent.configure = Mock(side_effect=AgentFailure('模型服务不可用'))
        self.assertEqual(agent.reply('进度？', 'u'), '模型服务不可用')

    def test_two_turns_in_one_session_are_serialized(self):
        entered, release = threading.Event(), threading.Event()
        active = 0
        def step(config, messages):
            nonlocal active
            active += 1
            self.assertEqual(active, 1)
            entered.set()
            release.wait(3)
            active -= 1
            return {'answer': '你想查询哪位成员？', 'citations': [], 'needs_clarification': True}
        agent = self.agent(step)
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(agent.run, '第一句', 'u')
            self.assertTrue(entered.wait(2))
            second = pool.submit(agent.run, '第二句', 'u')
            release.set()
            first.result(timeout=5)
            second.result(timeout=5)
        self.assertEqual(len(agent.sessions['u']['turns']), 2)

    def test_responses_success_with_null_error_is_accepted(self):
        class Response(io.BytesIO):
            status = 200
        data = {'error': None, 'status': 'completed', 'output': [
            {'type': 'message', 'content': [{'type': 'output_text', 'text': 'OK'}]}]}
        response = Response(json.dumps(data).encode())
        with patch('upstream.http.build_opener') as opener:
            opener.return_value.open.return_value = response
            result = transport('https://example.test/v1/responses', 'test-key', 'openai', {})
        self.assertTrue(result['ok'])

    def test_model_step_all_protocols_share_agent_contract(self):
        action = {'answer': '你想问哪个课题？', 'citations': [], 'needs_clarification': True}
        text = json.dumps(action)
        for protocol, data in (
            ('chat', {'choices': [{'message': {'content': text}}]}),
            ('responses', {'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}]}),
            ('anthropic', {'content': [{'type': 'text', 'text': text}]}),
            ('gemini', {'candidates': [{'content': {'parts': [{'text': text}]}}]}),
        ):
            with self.subTest(protocol=protocol), patch('feishu_agent.transport', return_value={'ok': True, 'data': data}) as send:
                self.assertEqual(model_step({**CONFIG, 'protocol': protocol}, [{'role': 'user', 'content': '你好'}]), action)
                self.assertEqual(send.call_args.kwargs['timeout'], 35)


if __name__ == '__main__':
    unittest.main()
