import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from feishu_demo import load_demo, render_demo_reply
from feishu_bot import ProjectBot


class FeishuDemoTests(unittest.TestCase):
    def test_overview_uses_existing_milestones_and_all_members(self):
        text = render_demo_reply('模拟进度')
        self.assertTrue(text.startswith('【模拟演示 · 非真实科研进度】'))
        self.assertEqual(text.count('模拟里程碑进度：80%'), 2)
        self.assertEqual(text.count('模拟里程碑进度：75%'), 1)
        for name in ('林沐', '陈一诺', '周予安', '苏可', '许知夏', '沈星河'):
            self.assertIn(name, text)
        self.assertIn('待完成：联调与交付', text)

    def test_details_include_completed_work_and_next_steps(self):
        text = render_demo_reply('模拟项目 p1')
        self.assertIn('24 / 24 通过', text)
        self.assertIn('SIM-013', text)
        self.assertIn('沙箱订单接口', text)
        self.assertNotIn('周予安', text)
        self.assertEqual(text, render_demo_reply('模拟课题 售后'))
        member = render_demo_reply('模拟成员 林沐')
        self.assertIn('96 / 100 一致', member)
        self.assertNotIn('陈一诺', member)

    def test_member_progress_does_not_claim_project_fully_complete(self):
        text = render_demo_reply('模拟成员进度')
        self.assertIn('第二位标注者', text)
        self.assertIn('供应商报价', text)
        self.assertIn('模拟均分不构成真实系统排名', text)
        self.assertNotIn('模拟里程碑进度：100%', text)
        self.assertLess(len(text), 6000)
        self.assertIn('陈一诺', render_demo_reply('模拟待办'))

    def test_unknown_and_ambiguous_queries_are_helpful(self):
        self.assertIn('未找到', render_demo_reply('模拟成员 不存在'))
        self.assertIn('未找到', render_demo_reply('模拟项目 unknown'))
        data = copy.deepcopy(load_demo())
        data['projects'][1]['name'] = '售后测试扩展'
        with patch('feishu_demo.load_demo', return_value=data):
            self.assertIn('匹配多个', render_demo_reply('模拟项目 售后'))
        self.assertIsNone(render_demo_reply('项目进度'))

    def test_demo_replies_without_fetching_or_writing_live_data(self):
        fetch, reply = Mock(side_effect=AssertionError('Live data must not be read')), Mock()
        bot = ProjectBot(fetch, reply, 'ou_bot')
        self.addCleanup(bot.close)
        data = SimpleNamespace(event=SimpleNamespace(
            sender=SimpleNamespace(sender_type='user', sender_id=SimpleNamespace(open_id='ou_student')),
            message=SimpleNamespace(message_id='demo-message', chat_id='oc_lab', chat_type='p2p',
                                    message_type='text', content='{"text":"模拟进度"}', mentions=[])))
        bot.on_message(data).result(timeout=5)
        fetch.assert_not_called()
        reply.assert_called_once()
        self.assertIn('非真实科研进度', reply.call_args.args[1])


if __name__ == '__main__':
    unittest.main()
