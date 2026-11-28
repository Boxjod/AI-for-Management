"""Public home, login, protected workspace and logout in a real browser."""
import json
import secrets
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright, expect
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
from portal import install_portal


def run():
    output = Path(__file__).resolve().parents[1] / 'test-results'
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        config = Path(tmp) / 'auth.json'
        config.write_text(json.dumps({'username': 'pm', 'password_hash': generate_password_hash('pmpmpm'),
            'session_secret': secrets.token_urlsafe(32), 'secure_cookie': False}))
        app = create_app(Path(tmp) / 'workspace.db', simulation=True, simulation_background=False)
        install_portal(app, config)
        server = make_server('127.0.0.1', 0, app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={'width':1440, 'height':1000}, reduced_motion='reduce')
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                response = page.goto(base)
                assert response.status == 200
                assert 'www-authenticate' not in response.headers
                expect(page.get_by_role('heading', level=1)).to_contain_text('留下看得见的进展')
                page.screenshot(path=str(output / 'portal-home-desktop.png'), full_page=True)
                page.set_viewport_size({'width':390, 'height':844})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.screenshot(path=str(output / 'portal-home-mobile.png'), full_page=True)
                page.get_by_role('link', name='登录工作台').click()
                expect(page).to_have_url(base+'/login')
                page.get_by_label('账号', exact=True).fill('pm')
                page.get_by_label('密码', exact=True).fill('wrong-password')
                page.get_by_role('button', name='登录', exact=False).click()
                expect(page.get_by_role('alert')).to_contain_text('账号或密码不正确')
                page.get_by_label('账号', exact=True).fill('pm')
                page.get_by_label('密码', exact=True).fill('pmpmpm')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.screenshot(path=str(output / 'portal-login-mobile.png'), full_page=True)
                page.get_by_role('button', name='登录', exact=False).click()
                expect(page).to_have_url(base+'/workspace')
                expect(page.locator('.project-card')).to_have_count(3)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.set_viewport_size({'width':1440, 'height':1000})
                page.locator('[data-page=upstream]').click()
                expect(page.locator('#upstream-config')).to_be_visible()
                page.reload()
                expect(page.locator('#upstream-config')).to_be_visible()
                page.get_by_role('button', name='退出登录').click()
                expect(page).to_have_url(base+'/')
                assert page.request.get(base+'/api/state').status == 401
                page.goto(base+'/workspace')
                expect(page).to_have_url(base+'/login')
                page.screenshot(path=str(output / 'portal-login-desktop.png'), full_page=True)
                assert not errors, errors
                browser.close()
                print('Portal browser flow passed on desktop and mobile.')
        finally:
            server.shutdown()
            server.server_close()
            app.extensions['simulation'].close()


if __name__ == '__main__':
    run()
