"""Deterministic quota cards. Approval authority comes from SDK event operators."""
import json
import logging
import os
import threading
from urllib import request
from urllib.parse import urlsplit

from upstream import NoRedirect

LOG = logging.getLogger(__name__)


def bridge_call(base_url, token, payload):
    parsed = urlsplit(base_url)
    if parsed.hostname not in ('127.0.0.1','localhost','::1') or parsed.scheme != 'http' or parsed.username or parsed.password:
        raise ValueError('Approval bridge must use local HTTP loopback')
    req = request.Request(base_url.rstrip('/')+'/v1/internal/operations',
                          data=json.dumps(payload).encode(),
                          headers={'Content-Type':'application/json','Authorization':'Bearer '+token})
    with request.build_opener(NoRedirect()).open(req,timeout=2) as response:
        return json.loads(response.read(1_000_000))


def quota_card(item, decided=None):
    target = item.get('project_name') or '个人预警额度'
    effect = '项目总预算及该学生的项目额度各增加申请量；不限额设置保持不限额。' if item.get('project_name') else '个人预警额度增加申请量；原本不限额则仅记录批准，不新增限制。'
    elements = [{'tag':'div','text':{'tag':'plain_text','content':
        f"学生：{item['student']}\n用途：{target}\n申请：{item['amount']:,} Token\n理由：{item['reason']}\n{effect}\n此审批不会给上游账户充值。\n申请号：{item['request_id']}"}}]
    if decided:
        elements.append({'tag':'div','text':{'tag':'plain_text','content':decided}})
    else:
        elements.append({'tag':'action','actions':[
            {'tag':'button','text':{'tag':'plain_text','content':title},'type':style,
             'value':{'request_id':item['request_id'],'decision':decision},
             'confirm':{'title':{'tag':'plain_text','content':'确认审批'},'text':{'tag':'plain_text','content':title+'此申请？'+effect}}}
            for title,style,decision in [('批准','primary','approved'),('拒绝','danger','rejected')]]})
    return {'config':{'wide_screen_mode':True,'update_multi':True},
            'header':{'template':'blue' if not decided else 'green','title':{'tag':'plain_text','content':'学生 Token 额度申请'}},'elements':elements}


def sdk_send_card(client, item):
    from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody
    body = (CreateMessageRequestBody.builder().receive_id(item['chat_id']).msg_type('interactive')
            .content(json.dumps(quota_card(item),ensure_ascii=False)).uuid(item['id']).build())
    response = client.im.v1.message.create(CreateMessageRequest.builder().receive_id_type('chat_id').request_body(body).build())
    if not response.success():
        raise RuntimeError('Feishu card rejected')
    return response.data.message_id


class ApprovalWorker:
    def __init__(self, call, send, approvers):
        self.call, self.send, self.approvers = call, send, set(approvers)
        self.stop = threading.Event()
        self.thread = None

    def once(self):
        item = self.call({'action':'claim'}).get('item')
        if not item:
            return
        result = {'action':'delivery','id':item['id'],'lease':item['lease']}
        try:
            result.update(ok=True,message_id=self.send(item))
        except Exception:
            result.update(ok=False)
        self.call(result)

    def run(self):
        while not self.stop.is_set():
            try:
                self.once()
            except Exception:
                LOG.warning('Approval delivery unavailable; pending requests remain in the platform.')
            self.stop.wait(5)

    def start(self):
        self.thread = threading.Thread(target=self.run,daemon=True,name='quota-card-delivery')
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=3)

    def callback(self, event):
        from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTriggerResponse
        try:
            actor = event.event.operator.open_id
            if actor not in self.approvers:
                return P2CardActionTriggerResponse({'toast':{'type':'error','content':'你不在额度审批人名单中。'}})
            value = event.event.action.value
            result = self.call({'action':'decide','actor':actor,'request_id':value['request_id'],'decision':value['decision']})['request']
            text = '已批准' if result['status']=='approved' else '已拒绝'
            item = {**result,'request_id':result['id']}
            return P2CardActionTriggerResponse({'toast':{'type':'success','content':text},
                'card':{'type':'raw','data':quota_card(item,text+' · '+str(result['decided_at']))}})
        except Exception:
            return P2CardActionTriggerResponse({'toast':{'type':'error','content':'审批未确认，请到平台查看状态；重复点击不会重复加额度。'}})


def configured_worker(client, base_url):
    token = os.environ.get('AI4M_APPROVAL_BRIDGE_TOKEN','')
    approvers = {s.strip() for s in os.environ.get('FEISHU_APPROVER_OPEN_IDS','').split(',') if s.strip()}
    if len(token)<32 or not approvers or not os.environ.get('FEISHU_APPROVAL_CHAT_ID'):
        return None
    return ApprovalWorker(lambda data:bridge_call(base_url,token,data),lambda item:sdk_send_card(client,item),approvers)
