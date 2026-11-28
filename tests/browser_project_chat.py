"""Browser checks for per-project Q&A, including a real local upstream connection."""
import json
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server, WSGIRequestHandler

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import create_app
from auth_support import browser_login, authenticated_client
from test_project_chat import fixture_answer
from upstream_fixture import KEY,mock_upstream


class QuietHandler(WSGIRequestHandler):
    def log(self,*args,**kwargs):
        pass


def run():
    out=Path(__file__).resolve().parents[1]/'test-results'
    out.mkdir(exist_ok=True)
    fail_next = [False]
    def respond(payload):
        if fail_next[0]:
            fail_next[0]=False
            return json.dumps({'answer':'错误引用[S999]','citations':[{'source_id':'S999','quote':'不存在的原文'}]})
        return fixture_answer(payload)
    with tempfile.TemporaryDirectory() as temp, mock_upstream('responses',responder=respond) as (upstream_url,calls):
        app=create_app(Path(temp)/'browser.db')
        server=make_server('127.0.0.1',0,app,threaded=True,request_handler=QuietHandler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        base=f'http://127.0.0.1:{server.server_port}'
        try:
            with sync_playwright() as p:
                browser=p.chromium.launch()
                page=browser.new_page(viewport={'width':1440,'height':1080})
                browser_login(page, app, base)
                errors=[]
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.goto(base)
                expect(page.locator('.project-chat-links')).to_have_count(3)
                page.locator('.project-card').first.get_by_role('link',name='进度问答').click()
                expect(page.locator('#chat-engine')).to_contain_text('本地资料查询')
                page.get_by_role('button',name='总结当前项目进度',exact=True).click()
                page.get_by_role('button',name='发送问题',exact=True).click()
                expect(page.locator('.chat-answer-text')).to_contain_text('0%')
                expect(page.locator('.chat-answer-text')).not_to_contain_text('周予安')
                page.locator('.chat-citations>summary').click()
                expect(page.locator('.chat-citations')).to_contain_text('林沐')
                page.evaluate('window.scrollTo(0,0)')
                page.screenshot(path=str(out/'project-chat-desktop.png'),full_page=True)
                # Unsaved drafts survive both background refresh and project switching.
                question=page.locator('#project-chat-form textarea')
                question.fill('下一步应该怎么做？')
                page.evaluate('signature="changed";refresh()')
                expect(question).to_have_value('下一步应该怎么做？')
                page.locator('.chat-project-link').nth(1).click()
                expect(page.locator('.chat-turn')).to_have_count(0)
                page.locator('.chat-project-link').first.click()
                expect(page.locator('#project-chat-form textarea')).to_have_value('下一步应该怎么做？')
                expect(page.locator('.chat-turn')).to_have_count(1)
                page.reload()
                expect(page.locator('.chat-turn')).to_have_count(1)
                # Configure a usable model through the real backend, then ask follow-ups.
                config=page.request.post(base+'/api/upstream',data={'base_url':upstream_url,'api_key':KEY}).json()
                tested=page.request.post(base+'/api/upstream/smoke',data={'revision':config['revision'],'model':'test-model','protocol':'responses'}).json()
                assert tested['smoke']['ok']
                page.locator('.chat-tabs').get_by_role('link',name='项目问答',exact=True).click()
                expect(page.locator('#chat-engine')).to_contain_text('test-model')
                expect(page.locator('.chat-turn')).to_have_count(0)
                question=page.locator('#project-chat-form textarea')
                question.fill('如何设计验证方案？<img src=x onerror=alert(1)>')
                question.press('Control+Enter')
                expect(page.locator('.chat-answer-text')).to_contain_text('这是项目资料中的回答')
                expect(page.locator('.chat-question img')).to_have_count(0)
                question.fill('进一步解释刚才的建议')
                page.get_by_role('button',name='发送问题',exact=True).click()
                expect(page.locator('.chat-answer-text')).to_have_count(2)
                assert len(calls[-1]['payload']['input'])==3
                fail_next[0]=True
                question.fill('请继续给出具体建议')
                page.get_by_role('button',name='发送问题',exact=True).click()
                expect(page.locator('.chat-answer .notice')).to_contain_text('引用校验')
                page.get_by_role('button',name='重试这个问题',exact=True).click()
                expect(page.locator('.chat-answer-text')).to_have_count(3)
                expect(page.locator('.chat-turn')).to_have_count(3)
                page.set_viewport_size({'width':390,'height':844})
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),'mobile horizontal overflow'
                page.evaluate('window.scrollTo(0,0)')
                page.screenshot(path=str(out/'project-chat-mobile.png'),full_page=True)
                page.reload()
                expect(page.locator('.chat-answer-text')).to_have_count(3)
                assert not errors,errors
                browser.close()
                print(json.dumps({'passed':True,'browser_errors':errors,'checks':['local progress','project isolation','draft preservation','citations','persistent history','Responses conversation','follow-up context','HTML escaping','mobile layout']}))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)


if __name__=='__main__':
    run()
