"""Browser approval flow using an isolated database and no external messaging."""
import os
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


class Quiet(WSGIRequestHandler):
    def log(self,*args,**kwargs):
        pass


def run():
    os.environ['AI4M_ENGINE']='offline'
    out=Path(__file__).resolve().parents[1]/'test-results'
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        app=create_app(Path(tmp)/'browser.db',simulation=False)
        setup=authenticated_client(app)
        settings=app.extensions.get('access_settings')
        if settings:
            setup.post('/api/login',json={'username':'mentor','password':settings['accounts']['mentor']})
        key=setup.post('/api/students/t1/keys',json={'label':'browser'}).json['api_key']
        server=make_server('127.0.0.1',0,app,threaded=True,request_handler=Quiet)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        base=f'http://127.0.0.1:{server.server_port}'
        try:
            with sync_playwright() as p:
                browser=p.chromium.launch()
                student=browser.new_page(viewport={'width':390,'height':844})
                errors=[]
                student.on('pageerror',lambda err:errors.append(str(err)))
                student.goto(base+'/student.html')
                student.locator('#key').fill(key)
                student.get_by_role('button',name='查看我的额度申请').click()
                expect(student.locator('#workspace')).to_be_visible()
                student.locator('#project').select_option('p1')
                student.locator('#amount').fill('2500')
                student.locator('#reason').fill('需要补充实验对照组，预计追加 2500 Token。')
                student.get_by_role('button',name='提交给老师审批').click()
                expect(student.locator('#requests')).to_contain_text('待审批')
                student.screenshot(path=str(out/'student-quota-mobile.png'),full_page=True)
                self_key=student.locator('#key').input_value()
                assert self_key==''
                teacher=browser.new_page(viewport={'width':1440,'height':1000})
                teacher.on('pageerror',lambda err:errors.append(str(err)))
                if settings:
                    teacher.request.post(base+'/api/login',data=json.dumps({'username':'mentor','password':settings['accounts']['mentor']}),headers={'Content-Type':'application/json'})
                teacher.goto(base+'/#operations')
                expect(teacher.locator('#operations-panel')).to_contain_text('2,500')
                teacher.locator('.ops-item').first.locator('summary').click()
                teacher.get_by_role('button',name='批准',exact=True).click()
                teacher.locator('#operations-form textarea').fill('已确认实验计划，批准补充额度。')
                teacher.get_by_role('button',name='确认并留痕').click()
                expect(teacher.locator('#project-dialog')).not_to_be_visible()
                expect(teacher.locator('#operations-panel')).to_contain_text('已批准')
                student.get_by_role('button',name='刷新审批结果').click()
                expect(student.locator('#requests')).to_contain_text('已批准')
                teacher.get_by_role('button',name='暂停新调用').click()
                teacher.locator('#operations-form textarea').fill('演练：检查上游额度。')
                teacher.get_by_role('button',name='确认并留痕').click()
                expect(teacher.locator('#operations-panel')).to_contain_text('模型调用已暂停')
                teacher.get_by_role('button',name='＋ 人工登记异常').click()
                teacher.locator('#operations-form textarea').fill('演练：上游维护，值班老师已接管。')
                teacher.get_by_role('button',name='确认并留痕').click()
                expect(teacher.locator('#operations-panel')).to_contain_text('人工登记')
                incident=teacher.locator('.ops-item').filter(has_text='演练：上游维护')
                incident.locator('summary').click()
                teacher.get_by_role('button',name='接管 / 更新 / 关闭').click()
                teacher.locator('#operations-form [name=owner]').fill('值班老师')
                teacher.locator('#operations-form [name=status]').select_option('resolved')
                teacher.locator('#operations-form textarea').fill('演练完成，冒烟测试通过。')
                teacher.get_by_role('button',name='确认并留痕').click()
                expect(teacher.locator('#operations-panel')).to_contain_text('已解决')
                teacher.screenshot(path=str(out/'operations-desktop.png'),full_page=True)
                teacher.set_viewport_size({'width':390,'height':844})
                teacher.screenshot(path=str(out/'operations-mobile.png'),full_page=True)
                assert teacher.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
                if settings:
                    teacher.request.post(base+'/api/login',data=json.dumps({'username':'admin','password':settings['accounts']['admin']}),headers={'Content-Type':'application/json'})
                    teacher.reload()
                    expect(teacher.locator('#operations-panel')).to_contain_text('应急预案')
                assert not errors,errors
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
    print('Student request, teacher approval, pause, incident resolution and mobile layout passed.')


if __name__=='__main__':
    run()
