"""Verify material submission/review UI alongside project-scoped student management."""
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server, WSGIRequestHandler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
from auth_support import browser_login


class Quiet(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


def run():
    with tempfile.TemporaryDirectory() as temp:
        app = create_app(Path(temp)/'verification.db', simulation=False)
        server = make_server('127.0.0.1', 0, app, threaded=True, request_handler=Quiet)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={'width':1440,'height':1050})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                browser_login(page, app, base)
                page.goto(base)
                project = page.locator('[data-collapse=project-p1]')
                project.locator('summary').click()
                project.locator('[data-detail=t1]').click()
                page.locator('[data-detail-fold=submit] > summary').click()
                material = page.locator('form[data-submission]')
                expect(material.locator('[name=project_id]')).to_have_value('p1')
                material.locator('[name=criterion_id]').select_option('t1-c1')
                material.locator('[name=title]').fill('合并验证材料')
                material.locator('[name=source]').fill('merge-original-record')
                material.locator('[name=content]').fill('已经整理退赔规则与判定流程，附完整记录及复查步骤，等待导师核对原始记录。')
                material.get_by_role('button', name='提交材料', exact=True).click()
                expect(page.locator('#detail-dialog')).not_to_be_visible()
                project.locator('[data-detail=t1]').click()
                criterion = page.locator('[data-detail-fold=t1-c1]')
                criterion.locator(':scope > summary').click()
                expect(criterion.locator(':scope > summary')).to_contain_text('待核验')
                criterion.locator('[data-detail-fold=review-t1-c1] > summary').click()
                review = criterion.locator('form[data-operation="/api/review"]')
                expect(review.locator('[name=project_id]')).to_have_value('p1')
                review.locator('[name=record_ref]').fill('merge-original-record')
                review.locator('[name=reason]').fill('已对照原始记录逐项确认该项目的交付结果。')
                review.get_by_role('button', name='保存复核').click()
                expect(page.locator('#detail-dialog')).not_to_be_visible()
                expect(project.locator('.mini-member').first).to_contain_text('1 / 3 项已核验')
                page.locator('nav [data-page=actions]').click()
                expect(page.locator('.operation-grid')).to_be_visible()
                page.locator('nav [data-page=operations]').click()
                expect(page.locator('#operations-panel')).to_contain_text('额度申请')
                student = browser.new_page()
                student.on('pageerror', lambda error: errors.append(str(error)))
                student.request.post(base+'/api/login', data={
                    'username':'linmu', 'password':app.extensions['access_settings']['accounts']['linmu']})
                student.goto(base+'/#members')
                expect(student.locator('nav [data-page=members]')).to_be_hidden()
                expect(student.locator('.project-card')).to_have_count(1)
                student.locator('nav [data-page=usage]').click()
                expect(student.locator('[data-correct-usage]')).to_have_count(0)
                expect(student.locator('details[data-collapse=ingest]')).to_have_count(0)
                assert not errors, errors
                browser.close()
                print('Project-scoped material submission, mentor verification, both operations pages and student permissions passed.')
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)


if __name__ == '__main__':
    run()
