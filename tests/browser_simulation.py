"""Real-time smoke test: auto-start, cross-page activity and shared live records."""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import http.cookiejar
from pathlib import Path

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
URL = 'http://127.0.0.1:8771'
OUT = ROOT/'test-results'
HTTP = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def snapshot():
    with HTTP.open(URL+'/api/state',timeout=5) as response:
        return json.load(response)


def run():
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        # Supplying a fresh path through the factory keeps test artifacts out of data/.
        script = 'from app import create_app; import os; create_app(os.environ["AI4M_TEST_DB"],simulation=True).run(port=8771,threaded=True)'
        env = {**os.environ,'AI4M_TEST_DB':str(Path(temp)/'sim.db')}
        server = subprocess.Popen([sys.executable,'-c',script],cwd=ROOT,env=env,
                                  stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    access=json.loads((Path(temp)/'sim.access.json').read_text(encoding='utf-8'))
                    credentials={'username':'mentor','password':access['accounts']['mentor']}
                    HTTP.open(urllib.request.Request(URL+'/api/login',data=json.dumps(credentials).encode(),headers={'Content-Type':'application/json'})).close()
                    first=snapshot()
                    break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError('Simulation server did not start')
            with sync_playwright() as p:
                browser = p.chromium.launch()
                context = browser.new_context(viewport={'width':1440,'height':1000})
                page = context.new_page()
                errors=[]
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.request.post(URL+'/api/login',data=credentials)
                page.goto(URL)
                expect(page.locator('#simulation-banner')).to_contain_text('模拟运行中')
                expect(page.locator('[data-page=activity]')).to_have_count(0)
                expect(page.locator('[data-live-student]')).to_have_count(6)
                expect(page.locator('.project-card')).to_have_count(3)
                expect(page.locator('.live-project-progress')).to_have_count(3)
                run_id=page.evaluate('state.simulation.run_id')
                page.locator('nav [data-page=members]').click()
                expect(page.locator('.live-student-inline')).to_have_count(6)
                page.locator('nav [data-page=usage]').click()
                expect(page.locator('#sample-call')).to_have_count(0)
                # Wall-clock run, not a browser-only animation or accelerated test clock.
                expect(page.locator('.log-record').first).to_be_visible(timeout=40000)
                page.locator('.log-record summary').first.click()
                expect(page.locator('.log-record[open]')).to_contain_text('连续模拟')
                expect(page.locator('.log-record[open]')).to_contain_text('工具：')
                page.screenshot(path=str(OUT/'simulation-usage.png'),full_page=True)
                page.reload()
                expect(page.locator('#simulation-banner')).to_be_visible()
                assert page.evaluate('state.simulation.run_id')==run_id
                page.locator('nav [data-page=dashboard]').click()
                expect(page.locator('.live-stream-row').first).to_be_visible()
                expect(page.locator('.page-heading.enter')).to_have_count(0)
                page.screenshot(path=str(OUT/'simulation-dashboard.png'),full_page=True)
                page.set_viewport_size({'width':390,'height':844})
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                page.screenshot(path=str(OUT/'simulation-mobile.png'),full_page=True)
                # Close every browser page; the server must keep simulating on its own.
                completed=snapshot()['simulation']['completed']
                context.close()
                deadline=time.monotonic()+12
                while time.monotonic()<deadline and snapshot()['simulation']['completed']<=completed:
                    time.sleep(1)
                after=snapshot()
                assert after['simulation']['completed']>completed
                second=browser.new_page()
                second.request.post(URL+'/api/login',data=credentials)
                second.goto(URL)
                expect(second.locator('#simulation-banner')).to_be_visible()
                assert second.evaluate('state.simulation.run_id')==run_id
                assert not errors,errors
                browser.close()
            print(json.dumps({'passed':True,'background_after_browser_closed':True,
                'shared_run':run_id,'completed':after['simulation']['completed'],'browser_errors':errors}))
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__=='__main__':
    run()
