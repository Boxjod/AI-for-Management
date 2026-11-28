"""Exercise resource allocation, automatic log analysis and offline HTML slides in Chromium."""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'test-results'
OUT.mkdir(exist_ok=True)


def run():
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        env = {**os.environ, 'AI4M_DB': str(Path(temp) / 'browser.db'), 'AI4M_PORT': '8766', 'AI4M_ENGINE': 'offline'}
        server = subprocess.Popen([sys.executable, 'app.py'], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen('http://127.0.0.1:8766/api/session', timeout=1).close()
                    break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError('Test server did not start')
            with sync_playwright() as p:
                browser = p.chromium.launch()
                context = browser.new_context(viewport={'width':1440,'height':1050}, device_scale_factor=1)
                page = context.new_page()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.on('console', lambda msg: errors.append(msg.text) if msg.type == 'error' else None)
                page.goto('http://127.0.0.1:8766')
                access = json.loads((Path(temp) / 'browser.access.json').read_text(encoding='utf-8'))
                expect(page.locator('#login-form')).to_be_visible()
                expect(page.get_by_label('账号', exact=True)).to_have_value('')
                expect(page.get_by_label('访问密码')).to_have_value('')
                expect(page.locator('#landing .credit')).to_have_count(0)
                page.get_by_label('账号', exact=True).fill('mentor')
                page.get_by_label('访问密码').fill(access['accounts']['mentor'])
                page.locator('#login-form').get_by_role('button', name='登录').click()
                expect(page.locator('.project-card')).to_have_count(3)
                expect(page.locator('.kpi')).to_have_count(4)
                expect(page.locator('details[open]')).to_have_count(0)
                assert page.get_by_text('提交工作成果').count() == 0
                page.screenshot(path=str(OUT / 'dashboard-desktop.png'), full_page=True)
                project = page.locator('.project-card').filter(has_text='电商小店')
                project.locator('summary').click()
                project.get_by_role('button',name='查看依据').nth(1).click()
                expect(page.locator('#detail-dialog')).to_be_visible()
                expect(page.locator('.detail-stats')).to_contain_text('0')
                expect(page.locator('.criterion[open]')).to_have_count(0)
                page.locator('.criterion summary').first.click()
                expect(page.locator('.criterion[open]')).to_have_count(1)
                page.locator('#detail-dialog .close-dialog').click()
                project.get_by_role('button',name='管理学生与额度').click()
                form = page.locator('#project-form')
                form.locator('[name=budget]').fill('1')
                form.get_by_role('button', name='保存分配').click()
                expect(form.get_by_role('alert')).to_contain_text('不能超过')
                errors.remove('Failed to load resource: the server responded with a status of 400 (BAD REQUEST)')
                form.locator('[name=budget]').fill('500000')
                form.locator('[data-quota=t2]').fill('180000')
                form.get_by_role('button', name='保存分配').click()
                expect(page.locator('#project-dialog')).not_to_be_visible()
                page.reload()
                expect(page.locator('.project-card').filter(has_text='电商小店')).to_contain_text('/ 500k')
                page.locator('nav [data-page=members]').click()
                expect(page.locator('tbody tr')).to_have_count(6)
                expect(page.locator('tbody tr').filter(has_text='陈一诺')).to_contain_text('180,000')
                page.screenshot(path=str(OUT / 'members-desktop.png'), full_page=True)

                teacher = context.new_page()
                teacher.goto('http://127.0.0.1:8766')
                teacher.locator('[data-collapse=project-p1]>summary').click()
                page.locator('nav [data-page=usage]').click()
                page.get_by_role('button', name='回放示例调用').click()
                expect(page.locator('.usage-summary')).to_contain_text('2 条含输入输出正文', timeout=15000)
                expect(teacher.locator('[data-collapse=project-p1] .mini-member').filter(has_text='陈一诺')).to_contain_text('0 / 3 项已核验', timeout=15000)
                expect(teacher.locator('[data-collapse=project-p1]')).to_have_attribute('open','')
                page.locator('.log-record').filter(has_text='陈一诺').locator('summary').click()
                expect(page.locator('.log-record[open] .transcript-grid')).to_contain_text('误判分析')
                page.screenshot(path=str(OUT / 'usage-desktop.png'), full_page=True)

                page.locator('nav [data-page=report]').click()
                frame = page.frame_locator('#report-frame')
                expect(frame.locator('#counter')).to_have_text(re.compile(r'^1 / [1-9]\d*$'))
                frame.get_by_role('button',name='下一页',exact=True).click()
                expect(frame.locator('#counter')).to_have_text(re.compile(r'^2 / [1-9]\d*$'))
                page.screenshot(path=str(OUT / 'report-desktop.png'), full_page=True)
                with page.expect_download() as download:
                    page.get_by_role('link',name='下载 HTML').click()
                report_path = OUT / 'AI4M-meeting.html'
                download.value.save_as(str(report_path))
                offline = context.new_page()
                offline.goto(report_path.as_uri())
                expect(offline.locator('#counter')).to_have_text(re.compile(r'^1 / [1-9]\d*$'))
                offline.keyboard.press('ArrowRight')
                expect(offline.locator('#counter')).to_have_text(re.compile(r'^2 / [1-9]\d*$'))
                offline.keyboard.press('End')
                expect(offline.locator('#next')).to_be_disabled()
                offline.close()

                # Import file interface as well as the simulated automatic ingestion path.
                page.locator('nav [data-page=usage]').click()
                page.locator('[data-collapse=ingest]>summary').click()
                page.locator('#usage-file').set_input_files(ROOT / 'examples/new-api-usage.json')
                page.get_by_role('button',name='导入并自动分析').click()
                expect(page.locator('#toast')).to_contain_text('接收')
                for route in ['dashboard','members','usage','report','actions']:
                    page.set_viewport_size({'width':390,'height':844})
                    page.goto('http://127.0.0.1:8766/#'+route)
                    expect(page.locator('h1')).to_be_visible()
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), route+' overflows'
                    if route == 'dashboard':
                        page.screenshot(path=str(OUT / 'dashboard-mobile.png'), full_page=True)
                assert not errors, errors
                browser.close()
                print(json.dumps({'passed':True,'browser_errors':errors,'checks':['collapsed details','project budget persistence','student allocation','automatic input/output analysis','cross-tab update','HTML slide controls','offline download','JSON import','four mobile layouts']},ensure_ascii=True))
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == '__main__':
    run()
