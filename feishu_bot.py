"""Feishu long-connection bot. Run alongside app.py: python feishu_bot.py."""
import argparse
import hashlib
import json
import logging
import os
import threading
import time
import urllib.request
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

# Reuse the application's .env loading without creating a database or web server.
from app import STATUS
from feishu_demo import render_demo_reply
from feishu_agent import ResearchAgent

LOG = logging.getLogger('ai4m.feishu')
HELP = ('我是 AI4M 课题组项目助手，可以直接用自然语言问我。\n'
        '例如：“帮我总结三个课题的进展”“林沐还差哪些工作？”\n'
        '也可以说“按演示数据讲讲语音课题”，再追问“谁需要我协调？”\n'
        '我会查询资料并注明依据；群聊请先 @我。')
NOTE = '口径：完成数按成员任务验收状态统计；依据覆盖率为成员验收权重覆盖率的平均值，不代表实际工时。Token 消耗不计入进度。'


def one_line(value):
    return ' '.join(str(value or '').split())


def bounded(text):
    # Stay comfortably below Feishu's text message size limit, including UTF-8.
    return text if len(text) <= 6000 else text[:5900] + '\n…内容较多，已截断；请按项目名称查询或在平台查看完整记录。'


def summary(project):
    members = project['members']
    complete = sum(m['status'] == 'complete' for m in members)
    assessed = [m for m in members if m['progress'] is not None]
    if not members:
        coverage = '暂无成员'
    elif len(assessed) != len(members):
        coverage = f'待评估（已评估 {len(assessed)}/{len(members)} 人）'
    else:
        coverage = f"{sum(m['progress'] for m in members) / len(members):.1f}%"
    return (f"{one_line(project['name'])} [{project['id']}]\n"
            f"任务完成 {complete}/{len(members)}；平均依据覆盖 {coverage}；待协调 {len(project['issues'])} 项")


def issue_lines(project):
    names = {m['id']: one_line(m['student']) for m in project['members']}
    return [f"• {names.get(i['task_id'], '成员')}：{one_line(i['title'])} → {one_line(i['action'])}"
            for i in project['issues']]


def render_reply(command, data):
    projects = data['projects']
    header = ['AI4M · 课题组项目进展', f"查询时间：{data['server_time']}（UTC）", NOTE]
    if data['running']:
        header.append('正在分析新记录，以下是目前已保存的评估，可能包含本轮部分结果。')
    if any(m.get('engine') == 'offline' for p in projects for m in p['members']):
        header.append('部分结果来自离线规则演示；初始内置项目及成员为虚构教学数据。')
    if command in {'项目进度', '项目完成情况', '课题组项目完成情况', '查看课题组的项目完成情况',
                   '查看项目进度', '项目列表', '进度', '项目', '总览'}:
        lines = [summary(p) for p in projects] or ['暂无项目，请先在平台创建项目并分配成员。']
        return bounded('\n\n'.join(header + lines + ['发送「项目 名称或ID」查看详情；发送「待办」查看待协调事项。']))
    if command in {'待办', '待协调', '风险'}:
        lines = [one_line(p['name']) + '\n' + '\n'.join(issue_lines(p)) for p in projects if p['issues']]
        return bounded('\n\n'.join(header + (lines or ['当前没有待协调事项。'])))
    query = command
    for prefix in ('项目 ', '项目：', '项目:', '查询 '):
        if query.startswith(prefix):
            query = query[len(prefix):].strip()
            break
    if not query:
        return HELP
    exact = [p for p in projects if query.casefold() in {p['id'].casefold(), p['name'].casefold()}]
    matches = exact or [p for p in projects if query.casefold() in p['name'].casefold()]
    if not matches:
        return '未找到匹配的项目。发送「项目列表」查看名称和ID。\n\n' + HELP
    if len(matches) > 1:
        return bounded('找到多个项目，请发送「项目 完整名称或ID」：\n' + '\n'.join(
            f"• {one_line(p['name'])} [{p['id']}]" for p in matches))
    p = matches[0]
    lines = header + [summary(p), one_line(p['description']), f"Token：{p['used']:,} / {p['budget']:,}"]
    for m in p['members']:
        coverage = f"{m['progress']}%" if m['progress'] is not None else '待评估'
        lines.append(f"• {one_line(m['student'])}｜{STATUS.get(m['status'], m['status'])}｜依据覆盖 {coverage}\n"
                     f"  {one_line(m['title'])}；截止 {m['due']}\n"
                     f"  最近评估：{m['assessed_at'] or '尚未评估'}")
    lines += ['待协调事项：\n' + ('\n'.join(issue_lines(p)) or '暂无')]
    return bounded('\n\n'.join(lines))


def fetch_progress(base_url):
    headers = {'Accept': 'application/json'}
    key = os.environ.get('AI4M_BOT_ACCESS_KEY', '')
    if key:
        headers['Authorization'] = 'Bearer ' + key
    request = urllib.request.Request(base_url.rstrip('/') + '/api/progress', headers=headers)
    with urllib.request.urlopen(request, timeout=8) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError('Progress response exceeds size limit')
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get('projects'), list):
        raise ValueError('Invalid progress response')
    return data


class ProjectBot:
    def __init__(self, fetch, reply, bot_open_id, allowed_chats=(), allowed_users=(), agent=None):
        self.fetch = fetch
        self.reply = reply
        self.agent = agent
        self.bot_open_id = bot_open_id
        self.allowed_chats = set(allowed_chats)
        self.allowed_users = set(allowed_users)
        self.lock = threading.Lock()
        self.seen = OrderedDict()
        self.pending = set()
        self.slots = threading.BoundedSemaphore(32)
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='feishu-reply')

    def on_message(self, data):
        event = getattr(data, 'event', None)
        message = getattr(event, 'message', None)
        sender = getattr(event, 'sender', None)
        if not message or not sender or sender.sender_type != 'user' or message.message_type != 'text':
            return
        if not message.message_id or message.chat_type not in {'p2p', 'group'}:
            return
        open_id = getattr(sender.sender_id, 'open_id', None)
        if self.allowed_chats and message.chat_id not in self.allowed_chats:
            return
        if self.allowed_users and open_id not in self.allowed_users:
            return
        mentions = message.mentions or []
        own_mentions = [m for m in mentions if getattr(m.id, 'open_id', None) == self.bot_open_id]
        if message.chat_type == 'group' and not own_mentions:
            return
        try:
            command = json.loads(message.content)['text']
        except (ValueError, TypeError, KeyError):
            return
        if not isinstance(command, str):
            return
        for mention in own_mentions:
            if mention.key:
                command = command.replace(mention.key, '')
        command = command.strip()
        mid = message.message_id
        # Do not share private context across users, chats or separate threads.
        scope = json.dumps([message.chat_id, open_id, getattr(message, 'thread_id', None)], ensure_ascii=False)
        session_id = hashlib.sha256(scope.encode()).hexdigest()
        with self.lock:
            if mid in self.seen or mid in self.pending:
                return
            if not self.slots.acquire(blocking=False):
                # Let the SDK return a failed acknowledgement so Feishu can retry.
                raise RuntimeError('Feishu reply queue is full')
            self.pending.add(mid)
            try:
                return self.pool.submit(self._process, mid, command, session_id)
            except RuntimeError:
                self.pending.remove(mid)
                self.slots.release()
                raise

    def _process(self, mid, command, session_id='local'):
        success = False
        try:
            if self.agent and command:
                try:
                    text = bounded(self.agent(command, session_id))
                except Exception as exc:
                    LOG.warning('Agent query failed (%s)', type(exc).__name__)
                    text = '项目助手暂时无法完成查询，请稍后再问；我没有生成新的进度结论。'
            elif command in {'', '帮助', 'help', '/help'}:
                text = HELP
            else:
                try:
                    demo = render_demo_reply(command)
                    text = bounded(demo) if demo is not None else render_reply(command, self.fetch())
                except Exception as exc:
                    LOG.warning('Progress query failed (%s)', type(exc).__name__)
                    text = '暂时无法读取项目进度，请确认 AI4M 网页服务已启动，稍后重新发送查询。'
            # Reuse one UUID on all attempts; a timeout may follow a successful send.
            reply_id = str(uuid.uuid5(uuid.NAMESPACE_URL, 'ai4m-feishu:' + mid))
            for attempt in range(3):
                try:
                    self.reply(mid, text, reply_id)
                    success = True
                    break
                except Exception as exc:
                    LOG.warning('Feishu reply failed (%s), attempt %s/3', type(exc).__name__, attempt + 1)
                    if attempt < 2:
                        time.sleep(attempt + 1)
        finally:
            with self.lock:
                self.pending.discard(mid)
                if success:
                    self.seen[mid] = True
                    while len(self.seen) > 2000:
                        self.seen.popitem(last=False)
            self.slots.release()

    def close(self):
        self.pool.shutdown(wait=True)


def bot_identity(client):
    import lark_oapi as lark
    request = (lark.BaseRequest.builder().http_method(lark.HttpMethod.GET)
               .uri('/open-apis/bot/v3/info').token_types({lark.AccessTokenType.TENANT}).build())
    response = client.request(request)
    if not response.success():
        raise RuntimeError(f'Bot identity request failed, code={response.code}')
    identity = json.loads(response.raw.content)['bot']['open_id']
    if not identity:
        raise ValueError('Bot open_id missing')
    return identity


def sdk_reply(client, message_id, text, reply_id):
    from lark_oapi.api.im.v1 import ReplyMessageRequest, ReplyMessageRequestBody
    body = (ReplyMessageRequestBody.builder().msg_type('text')
            .content(json.dumps({'text': text}, ensure_ascii=False)).uuid(reply_id).build())
    request = ReplyMessageRequest.builder().message_id(message_id).request_body(body).build()
    response = client.im.v1.message.reply(request)
    if not response.success():
        # Do not log the response body, credentials or research content.
        raise RuntimeError(f'Feishu reply rejected, code={response.code}')


def main():
    parser = argparse.ArgumentParser(description='AI4M 飞书长连接项目查询机器人')
    parser.add_argument('--check', action='store_true', help='检查配置、SDK和平台接口，不连接飞书或发送消息')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    app_id = os.environ.get('FEISHU_APP_ID', '').strip()
    secret = os.environ.get('FEISHU_APP_SECRET', '').strip()
    if not app_id or not secret:
        parser.exit(2, '请在 .env 设置 FEISHU_APP_ID 和 FEISHU_APP_SECRET。\n')
    try:
        import lark_oapi as lark
    except ImportError:
        parser.exit(2, '缺少飞书 SDK，请运行 python -m pip install -r requirements.txt。\n')
    base_url = os.environ.get('AI4M_BOT_BASE_URL', '').strip() or f"http://127.0.0.1:{os.environ.get('AI4M_PORT', '8765')}"
    try:
        data = fetch_progress(base_url)
    except Exception:
        parser.exit(2, '无法读取平台 /api/progress，请先启动或重启 app.py，并检查 AI4M_BOT_BASE_URL。\n')
    if args.check:
        print(f"本地检查通过：SDK 可导入，凭证已填写，平台返回 {len(data['projects'])} 个项目。未验证飞书凭证。")
        return
    client = (lark.Client.builder().app_id(app_id).app_secret(secret)
              .timeout(10).log_level(lark.LogLevel.ERROR).build())
    try:
        identity = bot_identity(client)
    except Exception:
        parser.exit(2, '无法获取飞书机器人身份，请检查网络、应用凭证和机器人能力是否已启用。\n')
    def ids(name):
        return {value.strip() for value in os.environ.get(name, '').split(',') if value.strip()}
    agent = ResearchAgent(lambda: fetch_progress(base_url))
    LOG.info('Natural-language project Agent enabled.')
    bot = ProjectBot(lambda: fetch_progress(base_url),
                     lambda mid, text, rid: sdk_reply(client, mid, text, rid), identity,
                     ids('FEISHU_ALLOWED_CHAT_IDS'), ids('FEISHU_ALLOWED_OPEN_IDS'), agent=agent.reply)
    from feishu_approvals import configured_worker
    approvals = configured_worker(client,base_url)
    builder = lark.EventDispatcherHandler.builder('', '').register_p2_im_message_receive_v1(bot.on_message)
    if approvals:
        builder.register_p2_card_action_trigger(approvals.callback)
        approvals.start()
    handler = builder.build()
    class LoggedWebSocketClient(lark.ws.Client):
        # SDK 1.9.0 logs the full connection URL at INFO. Record only readiness.
        async def _connect(self):
            await super()._connect()
            if self._conn is not None:
                LOG.info('Feishu long connection established.')

    ws = LoggedWebSocketClient(app_id, secret, event_handler=handler, log_level=lark.LogLevel.ERROR)
    try:
        LOG.info('Starting Feishu long connection; press Ctrl+C to stop.')
        ws.start()
    except KeyboardInterrupt:
        LOG.info('Stopping Feishu bot.')
    except Exception as exc:
        LOG.error('Feishu connection failed (%s); check app configuration and network.', type(exc).__name__)
        return 1
    finally:
        bot.close()
        if approvals:
            approvals.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
