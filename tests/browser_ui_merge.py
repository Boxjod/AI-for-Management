"""Latest landing/theme/chart UI must coexist with server roles and all functional routes."""
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server, WSGIRequestHandler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app


class Quiet(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


def run():
    out = Path(__file__).resolve().parents[1] / 'test-results'
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        app = create_app(Path(temp) / 'ui.db', simulation=False)
        server = make_server('127.0.0.1', 0, app, threaded=True, request_handler=Quiet)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={'width':1440,'height':1000})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.add_init_script("localStorage.setItem('ai4m-user', JSON.stringify({name:'forged mentor'}))")
                page.goto(base)
                expect(page.locator('#login-form')).to_be_visible()
                expect(page.locator('#main')).to_be_hidden()
                assert page.request.get(base+'/api/state').status == 401
                page.locator('[name=username]').fill('mentor')
                page.locator('[name=password]').fill('incorrect')
                page.locator('#login-form button[type=submit]').click()
                expect(page.locator('#login-form [role=alert]')).to_be_visible()
                expect(page.locator('html')).to_have_attribute('data-auth','out')
                page.locator('[name=password]').fill(app.extensions['access_settings']['accounts']['mentor'])
                page.locator('#login-form button[type=submit]').click()
                expect(page.locator('.project-card')).to_have_count(3)
                expect(page.locator('.kpi')).to_have_count(4)
                expect(page.locator('.activity-person')).to_have_count(6)
                page.locator('.topbar [data-pref=lang]').click()
                page.locator('.topbar [data-pref=theme]').click()
                expect(page.locator('html')).to_have_attribute('lang','en')
                expect(page.locator('html')).to_have_attribute('data-theme','light')
                for width in (1440,1000,390):
                    page.set_viewport_size({'width':width,'height':1000})
                    for route in ('dashboard','members','sessions','usage','actions','report','upstream','chat','operations'):
                        page.locator(f'nav [data-page={route}]').click()
                        expect(page.locator('body')).to_have_attribute('data-page',route)
                        expect(page.locator('#main h1')).to_be_visible()
                        page.wait_for_timeout(150)
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (width, route)
                    page.locator('nav [data-page=dashboard]').click()
                    page.emulate_media(reduced_motion='reduce')
                    page.reload()
                    expect(page.locator('.activity-person')).to_have_count(6)
                    page.screenshot(path=str(out/f'ui-merge-en-light-{width}.png'),full_page=True)
                    page.emulate_media(reduced_motion='no-preference')
                page.reload()
                expect(page.locator('.project-card')).to_have_count(3)
                expect(page.locator('html')).to_have_attribute('data-theme','light')
                page.locator('#logout').click()
                expect(page.locator('#login-form')).to_be_visible()
                expect(page.locator('#main')).to_be_empty()
                assert page.request.get(base+'/api/state').status == 401
                page.locator('[name=username]').fill('admin')
                page.locator('[name=password]').fill(app.extensions['access_settings']['accounts']['admin'])
                page.locator('#login-form button[type=submit]').click()
                expect(page.locator('body')).to_have_attribute('data-page','actions')
                expect(page.locator('nav [data-page=members]')).to_be_hidden()
                assert not errors, errors
                browser.close()
                print('Server login, forged storage rejection, logout, role isolation, preferences and all nine responsive routes passed.')
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)


if __name__ == '__main__':
    run()
