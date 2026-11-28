import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import create_app


def wait_for_task(client):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = client.get('/api/state').get_json()
        if not state['job']['running']:
            task = next(task for task in state['tasks'] if task['id'] == 't2')
            if task['assessment_error']:
                raise RuntimeError(task['assessment_error']['message'])
            return task, next(item for item in state['issues'] if item['kind'] == 'missing:t2-c2')
        time.sleep(.05)
    raise TimeoutError('评审未在 30 秒内完成')


def main():
    if os.environ.get('AI4M_ENGINE') != 'llm':
        raise RuntimeError('本次验收需要在线评审模式')
    data_dir = ROOT / 'data'
    data_dir.mkdir(exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix='online-acceptance-', dir=data_dir))
    path = directory / 'ai4m.db'
    app = create_app(path)
    mentor, student = app.test_client(), app.test_client()
    settings = json.loads(path.with_suffix('.access.json').read_text(encoding='utf-8'))
    for client, name in ((mentor, 'mentor'), (student, 'chenyinuo')):
        login = client.post('/api/login', json={'username': name, 'password': settings['accounts'][name]})
        if login.status_code != 200:
            raise RuntimeError('演示账号登录失败')

    sample = json.loads((ROOT / 'static' / 'sample-calls.json').read_text(encoding='utf-8'))
    call = sample['records'][0]
    report = next(part for part in call['input'].split('。') if '通过率' in part)
    cleaning = next(part for part in call['input'].split('。') if '去重' in part)
    call['messages'] = [{'role': 'assistant', 'content': report}, {'role': 'user', 'content': cleaning}]
    sample['records'] = [call]
    response = mentor.post('/api/usage/ingest', json=sample)
    if response.status_code != 202:
        raise RuntimeError(response.get_json().get('error', '导入失败'))
    first_suggestion, pending = wait_for_task(mentor)
    if (first_suggestion['assessment']['engine'], first_suggestion['assessment']['progress'], pending['status']) != ('llm', 0, 'open'):
        raise RuntimeError('第一次在线评审应保存建议，确认进度应为 0%')
    mentor_check = {'task_id': 't2', 'decision': 'accept', 'record_ref': call['request_id'],
                    'criterion_id': 't2-c1', 'evidence_id': first_suggestion['evidence'][-1]['id'],
                    'reason': '对照项目样例中的成员输入核对清洗步骤'}
    if mentor.post('/api/review', json=mentor_check).status_code != 202:
        raise RuntimeError('清洗项核验失败')
    before, _ = wait_for_task(mentor)
    if before['assessment']['progress'] != 30:
        raise RuntimeError('清洗项核验后应为 30%')

    response = student.post('/api/evidence', json={'task_id': 't2', 'criterion_id': 't2-c2', 'title': '质量报告',
                            'content': report, 'source': '项目演示样例中的质量报告原文', 'request_id': 'online-quality-report'})
    if response.status_code != 202:
        raise RuntimeError(response.get_json().get('error', '提交失败'))
    submitted, pending = wait_for_task(mentor)
    suggestion = submitted['assessment']['criteria'][1]['suggestion']
    if (submitted['assessment']['engine'], submitted['assessment']['progress'], pending['status']) != ('llm', 30, 'open'):
        raise RuntimeError('学生补交后，确认进度应保持 30%，待办应打开')
    if suggestion['status'] != 'pass' or not suggestion['quote'] or suggestion['quote'] not in report:
        raise RuntimeError('本次模型未给出带原文的通过建议')

    quality_check = {**mentor_check, 'criterion_id': 't2-c2', 'evidence_id': response.get_json()['evidence_id'],
                     'reason': '演示中已对照项目样例中的质量报告原文'}
    if mentor.post('/api/review', json=quality_check).status_code != 202:
        raise RuntimeError('质量验证项核验失败')
    after, resolved = wait_for_task(mentor)
    criterion = next(item for item in after['assessment']['criteria'] if item['id'] == 't2-c2')
    if (after['assessment']['engine'], after['assessment']['progress'], resolved['status']) != ('llm', 70, 'resolved'):
        raise RuntimeError('导师确认后进度应为 70%，质量验证待办应关闭')
    if not criterion['quote'] or criterion['quote'] not in report or criterion['evidence_id'] != response.get_json()['evidence_id']:
        raise RuntimeError('质量报告引文无法定位')

    with app.extensions['ai4m']['db']() as conn:
        runs = conn.execute('SELECT id,result FROM assessments WHERE id IN (?,?)',
                            (first_suggestion['run_id'], submitted['run_id'])).fetchall()
        if len(runs) != 2 or any(json.loads(row['result'])['engine'] != 'llm' for row in runs):
            raise RuntimeError('SQLite 未保存两次在线评审')
    record = {'model': os.environ['AI4M_MODEL'], 'engine': 'llm', 'database': str(path),
              'first_model_run': first_suggestion['run_id'],
              'before': {'run_id': before['run_id'], 'progress': 30, 'quality_issue': 'open'},
              'after_submission': {'run_id': submitted['run_id'], 'suggestion': suggestion['status'],
                                   'progress': 30, 'quality_issue': 'open'},
              'after': {'run_id': after['run_id'], 'progress': 70, 'quality_issue': resolved['status'],
                        'quote': criterion['quote'], 'evidence_id': criterion['evidence_id']}}
    (directory / 'acceptance.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(record, ensure_ascii=False))


if __name__ == '__main__':
    main()
