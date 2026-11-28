"""Exercise administrator setup against a real local HTTP upstream fixture."""
import json
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
from auth_support import browser_login, authenticated_client
from upstream_fixture import KEY, mock_upstream


def run():
    out = Path(__file__).resolve().parents[1] / 'test-results'
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temp, mock_upstream('responses') as (upstream_url, calls):
        app = create_app(Path(temp) / 'browser.db')
        server = make_server('127.0.0.1', 0, app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f'http://127.0.0.1:{server.server_port}/#upstream'
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={'width':1440,'height':1000})
                browser_login(page, app, f'http://127.0.0.1:{server.server_port}')
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(url)
                form = page.locator('#upstream-config')
                expect(form).to_be_visible()
                expect(page.get_by_role('button',name='运行冒烟测试')).to_be_disabled()
                form.locator('[name=base_url]').fill(upstream_url)
                form.locator('[name=api_key]').fill(KEY)
                form.get_by_role('button',name='保存并检测').click()
                expect(page.locator('#upstream-status')).to_contain_text('模型目录检测完成',timeout=15000)
                expect(form.locator('[name=api_key]')).to_have_value('')
                expect(page.locator('.upstream-model')).to_have_count(1)
                page.locator('.upstream-model').click()
                page.get_by_role('button',name='运行冒烟测试').click()
                expect(page.locator('.upstream-test-result')).to_contain_text('测试通过',timeout=15000)
                expect(page.locator('.upstream-test-result')).to_contain_text('OpenAI Responses')
                expect(page.locator('.upstream-test-result')).to_contain_text('OK')
                assert KEY not in page.content()
                page.screenshot(path=str(out / 'upstream-desktop.png'),full_page=True)
                page.reload()
                expect(page.locator('.upstream-test-result')).to_contain_text('测试通过')
                expect(page.locator('#upstream-config [name=api_key]')).to_have_value('')
                page.locator('#upstream-model-search').fill('missing-model')
                expect(page.locator('.upstream-model')).to_have_count(0)
                page.locator('#upstream-model-search').fill('test')
                expect(page.locator('.upstream-model')).to_have_count(1)
                page.locator('#upstream-config [name=base_url]').fill(upstream_url+'/custom')
                expect(page.get_by_role('button',name='运行冒烟测试')).to_be_disabled()
                # Background project refresh must not destroy unfinished configuration edits.
                page.evaluate('signature = "force-background-change"; refresh()')
                expect(page.locator('#upstream-config [name=base_url]')).to_have_value(upstream_url+'/custom')
                page.reload()
                expect(page.locator('.upstream-test-result')).to_be_visible()
                page.set_viewport_size({'width':390,'height':844})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'mobile overflow'
                page.screenshot(path=str(out / 'upstream-mobile.png'),full_page=True)
                # Authentication failures remain readable and do not claim success.
                page.locator('#upstream-config [name=api_key]').fill('invalid-key')
                page.get_by_role('button',name='保存并检测').click()
                expect(page.locator('#upstream-status')).to_contain_text('未获取模型目录',timeout=15000)
                page.locator('#upstream-smoke [name=model]').fill('test-model')
                page.get_by_role('button',name='运行冒烟测试').click()
                expect(page.locator('.upstream-test-result')).to_contain_text('测试未通过')
                expect(page.locator('.upstream-test-result')).to_contain_text('401')
                assert not errors, errors
                browser.close()
                print(json.dumps({'passed':True,'browser_errors':errors,'upstream_requests':len(calls)},ensure_ascii=True))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


if __name__ == '__main__':
    run()
