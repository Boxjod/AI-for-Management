"""Teacher workflow: student -> projects -> key -> workspace -> usage breakdown."""
import base64
import json
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server,WSGIRequestHandler

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import create_app
from auth_support import browser_login, authenticated_client
from upstream_fixture import KEY,mock_upstream


class Quiet(WSGIRequestHandler):
    def log(self,*args,**kwargs):
        pass


def run():
    out=Path(__file__).resolve().parents[1]/'test-results'
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temp,mock_upstream() as (upstream_url,calls):
        app=create_app(Path(temp)/'browser.db')
        server=make_server('127.0.0.1',0,app,threaded=True,request_handler=Quiet)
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
                page.goto(base+'/#members')
                page.get_by_role('button',name='添加学生').click()
                form=page.locator('#student-form')
                form.locator('[name=name]').fill('林测试')
                form.locator('[name=username]').fill('lin.test')
                form.get_by_role('button',name='保存学生').click()
                expect(page.locator('#project-dialog')).not_to_be_visible()
                expect(page.locator('tbody tr')).to_have_count(7)
                state=page.request.get(base+'/api/state').json()
                sid=next(s['id'] for s in state['students'] if s['username']=='lin.test')
                page.locator('nav [data-page=dashboard]').click()
                # Create a new project and assign this student with no personal quota.
                page.get_by_role('button',name='新建项目').click()
                form=page.locator('#project-form')
                form.locator('[name=name]').fill('新增跨项目开发')
                form.locator('[name=budget]').fill('80000')
                form.locator(f'[name=member][value="{sid}"]').check()
                form.locator(f'[data-title="{sid}"]').fill('接口开发与验证')
                expect(form.locator(f'[data-quota="{sid}"]')).to_have_value('')
                form.get_by_role('button',name='保存分配').click()
                expect(page.locator('#project-dialog')).not_to_be_visible()
                expect(page.locator('.project-card')).to_have_count(4)
                pid=next(p['id'] for p in page.request.get(base+'/api/state').json()['projects'] if p['name']=='新增跨项目开发')
                page.locator('.project-card').first.locator('.icon-button').click()
                form=page.locator('#project-form')
                form.locator(f'[name=member][value="{sid}"]').check()
                form.locator(f'[data-title="{sid}"]').fill('辅助规则验证')
                form.get_by_role('button',name='保存分配').click()
                expect(page.locator('#project-dialog')).not_to_be_visible()
                page.locator('nav [data-page=members]').click()
                row=page.locator('tbody tr').filter(has_text='林测试')
                expect(row).to_contain_text('新增跨项目开发')
                expect(row).to_contain_text('辅助规则验证')
                row.get_by_role('button',name='学生 / Key / 目录').click()
                page.get_by_role('button',name='创建 API Key',exact=True).click()
                expect(page.locator('#student-key-once')).to_be_visible()
                issued_key=page.locator('#issued-key').input_value()
                assert issued_key.startswith('sk-ai4m-')
                # Bind the new project to a Windows workspace.
                form=page.locator('#student-directory-form')
                form.locator('[name=directory]').fill('D:/work/项目开发')
                form.locator('[name=project_id]').select_option(pid)
                form.get_by_role('button',name='保存目录规则').click()
                expect(page.locator('#student-directory-list')).to_contain_text('d:/work/项目开发')
                expect(page.locator('#student-key-once')).not_to_be_visible()
                page.locator('#project-dialog .close-dialog').click()
                page.request.post(base+'/api/upstream',data={'base_url':upstream_url,'api_key':KEY})
                for cwd in ('D:/work/项目开发/src','D:/scratch',None):
                    meta=base64.b64encode(json.dumps({'working_directory':cwd,'session_id':'browser-session','device_id':'student-pc'},ensure_ascii=False).encode()).decode()
                    response=page.request.post(base+'/v1/chat/completions',headers={'Authorization':'Bearer '+issued_key,'X-AI4M-Metadata':meta},data={'model':'test-model','messages':[{'role':'user','content':'hello'}]})
                    assert response.ok,response.text()
                page.reload()
                expect(page.locator('tbody tr').filter(has_text='林测试')).to_contain_text('开发探索 9')
                expect(page.locator('tbody tr').filter(has_text='林测试')).to_contain_text('待归属 9')
                page.screenshot(path=str(out/'pipeline-students-desktop.png'),full_page=True)
                page.locator('nav [data-page=sessions]').click()
                page.locator('#session-student').select_option(sid)
                expect(page.locator('.session-table tbody tr')).to_have_count(3)
                expect(page.locator('.session-table')).to_contain_text('新增跨项目开发')
                expect(page.locator('.session-table')).to_contain_text('日常开发与探索')
                expect(page.locator('.session-table')).to_contain_text('待归属')
                page.screenshot(path=str(out/'pipeline-sessions-desktop.png'),full_page=True)
                page.set_viewport_size({'width':390,'height':844})
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                page.screenshot(path=str(out/'pipeline-sessions-mobile.png'),full_page=True)
                page.goto(base+'/#members')
                expect(page.locator('tbody tr')).to_have_count(7)
                # Check every frame: perspective entry animations can briefly widen tall tables.
                overflow = page.evaluate('''() => new Promise(resolve => {
                    const start = performance.now();
                    let maxWidth = 0;
                    function frame() {
                        maxWidth = Math.max(maxWidth, document.documentElement.scrollWidth);
                        if (performance.now() - start < 1400) requestAnimationFrame(frame);
                        else resolve(Math.max(0, maxWidth - innerWidth));
                    }
                    frame();
                })''')
                assert overflow == 0, f'Mobile entry animation overflowed by {overflow}px'
                page.locator('tbody tr').filter(has_text='林测试').get_by_role('button',name='学生 / Key / 目录').click()
                page.get_by_role('button',name='停用',exact=True).click()
                expect(page.locator('#student-key-list')).to_contain_text('已停用')
                assert page.request.get(base+'/v1/models',headers={'Authorization':'Bearer '+issued_key}).status==401
                assert not errors,errors
                browser.close()
                print(json.dumps({'passed':True,'browser_errors':errors,'checks':['student creation','multiple projects','unlimited quota','key issuance','directory mapping','project/exploration/unassigned accounting','mobile layouts','key revocation']}))
        finally:
            server.shutdown();server.server_close();thread.join(3)


if __name__=='__main__':
    run()
