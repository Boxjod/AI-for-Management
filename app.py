"""AI4M local teaching prototype. Run: python app.py"""
import hashlib
import io
import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, request, send_file
from werkzeug.exceptions import HTTPException

from engine import assess
from seed import demo_tasks
from workspace import install_workspace
from slides import SCRIPT_HASH

ROOT = Path(__file__).resolve().parent
for line in (ROOT / '.env').read_text(encoding='utf-8-sig').splitlines() if (ROOT / '.env').exists() else []:
    if line.strip() and not line.lstrip().startswith('#') and '=' in line:
        key, value = line.split('=', 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))

STATUS = {'active': '进行中', 'complete': '已完成', 'blocked': '受阻', 'review': '待复核', 'overdue': '已逾期', 'pending': '待提交'}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def uid(prefix):
    return prefix + '-' + uuid.uuid4().hex[:12]


def encode(value):
    return json.dumps(value, ensure_ascii=False)


def create_app(db_path=None):
    app = Flask(__name__, static_folder='static', static_url_path='')
    app.config['MAX_CONTENT_LENGTH'] = 1024 * 1024
    dbfile = Path(db_path or os.environ.get('AI4M_DB', ROOT / 'data' / 'ai4m.db'))
    dbfile.parent.mkdir(parents=True, exist_ok=True)
    lock = threading.RLock()
    job = {'running': False, 'done': 0, 'total': 0, 'message': '等待巡检', 'error': None}

    @contextmanager
    def db():
        conn = sqlite3.connect(dbfile, timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    with db() as conn:
        conn.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, student TEXT, username TEXT UNIQUE,
          role TEXT, title TEXT, goal TEXT, due TEXT, criteria TEXT);
        CREATE TABLE IF NOT EXISTS evidence (id TEXT PRIMARY KEY, task_id TEXT REFERENCES tasks(id),
          title TEXT, content TEXT, source TEXT, reported_progress INTEGER, blocker TEXT, created_at TEXT,
          fingerprint TEXT UNIQUE, request_id TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS assessments (id TEXT PRIMARY KEY, task_id TEXT REFERENCES tasks(id),
          result TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS issues (id TEXT PRIMARY KEY, task_id TEXT REFERENCES tasks(id), kind TEXT,
          title TEXT, action TEXT, status TEXT, created_at TEXT, resolved_at TEXT, UNIQUE(task_id,kind));
        CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, task_id TEXT, run_id TEXT,
          tool TEXT, message TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS reviews (id TEXT PRIMARY KEY, task_id TEXT REFERENCES tasks(id),
          criterion_id TEXT, decision TEXT, reason TEXT, evidence_id TEXT, quote TEXT, snapshot TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS usage (id TEXT PRIMARY KEY, student TEXT, model TEXT, tokens INTEGER, created_at TEXT, source TEXT);
        ''')
        columns = {r['name'] for r in conn.execute('PRAGMA table_info(usage)')}
        for name, kind in [('project_id', 'TEXT'), ('task_id', 'TEXT'), ('prompt_tokens', 'INTEGER'),
                           ('completion_tokens', 'INTEGER'), ('input_text', 'TEXT'), ('output_text', 'TEXT'),
                           ('request_id', 'TEXT')]:
            if name not in columns:
                conn.execute(f'ALTER TABLE usage ADD COLUMN {name} {kind}')
        conn.executescript('''
        CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, budget INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS allocations (task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
          project_id TEXT NOT NULL REFERENCES projects(id), quota INTEGER NOT NULL);
        ''')

    def log(conn, task_id, run_id, tool, message):
        conn.execute('INSERT INTO events VALUES (?,?,?,?,?,?)', (uid('event'), task_id, run_id, tool, message, now()))

    def get_task(conn, task_id):
        row = conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not row:
            raise ValueError('任务不存在')
        task = dict(row)
        task['criteria'] = json.loads(task['criteria'])
        return task

    def evaluate(task_id, force_offline=False):
        with db() as conn:
            task = get_task(conn, task_id)
            evidence = [dict(r) for r in conn.execute('SELECT * FROM evidence WHERE task_id=? ORDER BY rowid', (task_id,))]
            snapshot = evidence[-1]['id'] if evidence else ''
            reviews = {r['criterion_id']: dict(r) for r in conn.execute(
                'SELECT * FROM reviews WHERE task_id=? AND snapshot=? ORDER BY rowid', (task_id, snapshot))}
        result = assess(task, evidence, reviews, force_offline)
        run_id = uid('run')
        with db() as conn:
            log(conn, task_id, run_id, 'read_evidence', f'读取 {len(evidence)} 条自动提取或历史记录、{len(task["criteria"])} 项验收标准。')
            log(conn, task_id, run_id, 'assess_criteria', ('大模型语义评审' if result['engine'] == 'llm' else '离线规则演示') + '：' + result['summary'])
            log(conn, task_id, run_id, 'validate_citations', '逐项校验证据引用；进度按已通过验收项权重计算。')
            conn.execute('INSERT INTO assessments VALUES (?,?,?,?)', (run_id, task_id, encode(result), now()))
            kinds = {p['kind'] for p in result['issues']}
            for old in conn.execute('SELECT * FROM issues WHERE task_id=? AND status="open"', (task_id,)).fetchall():
                if old['kind'] not in kinds:
                    conn.execute('UPDATE issues SET status="resolved",resolved_at=? WHERE id=?', (now(), old['id']))
                    log(conn, task_id, run_id, 'resolve_issue', '复评后自动关闭：' + old['title'])
            for issue in result['issues']:
                conn.execute('''INSERT INTO issues VALUES (?,?,?,?,?,'open',?,NULL)
                  ON CONFLICT(task_id,kind) DO UPDATE SET title=excluded.title,action=excluded.action,status='open',resolved_at=NULL''',
                             (uid('issue'), task_id, issue['kind'], issue['title'], issue['action'], now()))
            log(conn, task_id, run_id, 'write_state', f'写入进度 {result["progress"]}% / {STATUS[result["status"]]}；当前 {len(kinds)} 项异常。')
        return result

    def seed():
        with db() as conn:
            for table in ['reviews', 'events', 'issues', 'assessments', 'evidence', 'usage', 'tasks']:
                conn.execute('DELETE FROM ' + table)
            for t in demo_tasks():
                conn.execute('INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?)',
                             tuple(t[k] for k in ['id', 'student', 'username', 'role', 'title', 'goal', 'due']) + (encode(t['criteria']),))
                if t['content']:
                    conn.execute('INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?)',
                                 (uid('ev'), t['id'], '示例 · 阶段成果记录', t['content'], '内置虚构案例',
                                  t['reported'], t['blocker'], now(), 'seed-' + t['id'], 'seed-' + t['id']))
                conn.execute('INSERT INTO usage (id,student,model,tokens,created_at,source) VALUES (?,?,?,?,?,?)',
                             ('demo-' + t['id'], t['student'], '示例模型', t['tokens'], now(), '虚构演示'))
        if 'workspace_setup' in app.extensions:
            app.extensions['workspace_setup'](reset=True)
        for t in demo_tasks():
            evaluate(t['id'], force_offline=True)

    def worker(ids):
        try:
            for i, task_id in enumerate(ids):
                evaluate(task_id)
                with lock:
                    job.update(done=i + 1, message=f'已完成 {i + 1}/{len(ids)} 项评估')
        except Exception:
            app.logger.exception('Assessment job failed')
            with lock:
                job.update(error='巡检执行失败，已保留原始记录；请检查服务日志并重试。')
        finally:
            with lock:
                job['running'] = False

    def launch(ids):
        # All callers hold lock so evidence/reviews cannot race with an assessment.
        job.update(running=True, done=0, total=len(ids), message='读取成果与验收标准…', error=None)
        threading.Thread(target=worker, args=(ids,), daemon=True).start()

    def require_idle():
        if job['running']:
            return jsonify(error='智能体正在评估，请等待本次完成后再提交。'), 409
        return None

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError('请提交 JSON 对象')
        return data

    def string(data, key, minimum=0, maximum=6000):
        value = data.get(key, '')
        if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
            raise ValueError(f'{key} 需要 {minimum}–{maximum} 个字符')
        return value.strip()

    @app.before_request
    def local_origin_guard():
        if request.method == 'POST':
            origin = request.headers.get('Origin')
            if origin and origin != request.host_url.rstrip('/'):
                return jsonify(error='不接受跨站写入请求'), 403

    @app.after_request
    def headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Content-Security-Policy'] = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
        if request.path == '/api/report/slides':
            response.headers['Content-Security-Policy'] = f"default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{SCRIPT_HASH}'; frame-ancestors 'self'"
        return response

    @app.errorhandler(ValueError)
    def bad_request(exc):
        return jsonify(error=str(exc)), 400

    @app.errorhandler(HTTPException)
    def http_error(exc):
        return jsonify(error='请求体过大，最大 1 MB' if exc.code == 413 else exc.description), exc.code

    @app.get('/')
    def index():
        return app.send_static_file('index.html')

    @app.get('/api/state')
    def state():
        with db() as conn:
            tasks = []
            for row in conn.execute('SELECT id FROM tasks ORDER BY id').fetchall():
                t = get_task(conn, row['id'])
                a = conn.execute('SELECT * FROM assessments WHERE task_id=? ORDER BY rowid DESC LIMIT 1', (t['id'],)).fetchone()
                t['assessment'] = json.loads(a['result']) if a else None
                t['assessed_at'] = a['created_at'] if a else None
                t['run_id'] = a['id'] if a else None
                t['evidence'] = [dict(e) for e in conn.execute('SELECT id,title,content,source,reported_progress,blocker,created_at,request_id FROM evidence WHERE task_id=? ORDER BY rowid', (t['id'],))]
                t['tokens'] = conn.execute('SELECT COALESCE(SUM(tokens),0) FROM usage WHERE student=?', (t['student'],)).fetchone()[0]
                tasks.append(t)
            issues = [dict(r) for r in conn.execute('SELECT issues.*,tasks.student,tasks.title AS task_title FROM issues JOIN tasks ON tasks.id=issues.task_id ORDER BY issues.rowid DESC')]
            events = [dict(r) for r in conn.execute('SELECT events.*,tasks.student FROM events LEFT JOIN tasks ON tasks.id=events.task_id ORDER BY events.rowid DESC LIMIT 120')]
            usage = [dict(r) for r in conn.execute('SELECT student,model,SUM(tokens) AS tokens,source FROM usage GROUP BY student,model,source')]
            workspace = app.extensions['workspace_state'](conn)
        with lock:
            job_snapshot = dict(job)
        return jsonify(tasks=tasks, issues=issues, events=events, usage=usage, job=job_snapshot, **workspace,
                       engine=os.environ.get('AI4M_ENGINE', 'offline'),
                       model_configured=all(os.environ.get(k) for k in ['AI4M_BASE_URL', 'AI4M_API_KEY', 'AI4M_MODEL']),
                       server_time=now(), demo=True)

    @app.post('/api/run')
    def run():
        with lock:
            busy = require_idle()
            if busy:
                return busy
            data = body()
            with db() as conn:
                if data.get('task_id'):
                    ids = [get_task(conn, string(data, 'task_id', 1, 50))['id']]
                else:
                    ids = [r['id'] for r in conn.execute('SELECT id FROM tasks')]
            launch(ids)
        return jsonify(ok=True), 202

    @app.post('/api/evidence')
    def submit():
        data = body()
        task_id = string(data, 'task_id', 1, 50)
        title = string(data, 'title', 2, 120)
        content = string(data, 'content', 20, 6000)
        blocker = string(data, 'blocker', 0, 400)
        source = string(data, 'source', 1, 80)
        request_id = string(data, 'request_id', 8, 100)
        reported = data.get('reported_progress')
        if type(reported) is not int or not 0 <= reported <= 100:
            raise ValueError('自报进度必须是 0–100 的整数')
        fingerprint = hashlib.sha256(encode([task_id, title, content, blocker, reported, source]).encode()).hexdigest()
        with lock:
            with db() as conn:
                get_task(conn, task_id)
                existing = conn.execute('SELECT id,fingerprint FROM evidence WHERE request_id=? OR fingerprint=?', (request_id, fingerprint)).fetchone()
                if existing:
                    if existing['fingerprint'] != fingerprint:
                        raise ValueError('请求标识已用于其他内容')
                    return jsonify(ok=True, duplicate=True, evidence_id=existing['id'])
                busy = require_idle()
                if busy:
                    return busy
                count = conn.execute('SELECT COUNT(*) FROM evidence WHERE task_id=?', (task_id,)).fetchone()[0]
                if count >= 30:
                    raise ValueError('初版每项任务最多 30 条成果记录')
                eid = uid('ev')
                conn.execute('INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?)',
                             (eid, task_id, title, content, source, reported, blocker, now(), fingerprint, request_id))
                log(conn, task_id, None, 'submit_evidence', '收到成果：' + title)
            launch([task_id])
        return jsonify(ok=True, evidence_id=eid, duplicate=False), 202

    @app.post('/api/review')
    def review():
        data = body()
        task_id = string(data, 'task_id', 1, 50)
        cid = string(data, 'criterion_id', 1, 50)
        reason = string(data, 'reason', 8, 500)
        decision = string(data, 'decision', 1, 20)
        eid = string(data, 'evidence_id', 0, 50)
        if decision not in {'accept', 'reject'}:
            raise ValueError('复核决定无效')
        with lock:
            busy = require_idle()
            if busy:
                return busy
            with db() as conn:
                t = get_task(conn, task_id)
                if cid not in {c['id'] for c in t['criteria']}:
                    raise ValueError('验收项不存在')
                ev = conn.execute('SELECT * FROM evidence WHERE id=? AND task_id=?', (eid, task_id)).fetchone()
                if decision == 'accept' and not ev:
                    raise ValueError('通过验收必须绑定本任务的成果证据')
                last = conn.execute('SELECT id FROM evidence WHERE task_id=? ORDER BY rowid DESC LIMIT 1', (task_id,)).fetchone()
                quote = ev['content'][:300] if ev else ''
                conn.execute('INSERT INTO reviews VALUES (?,?,?,?,?,?,?,?,?)',
                             (uid('review'), task_id, cid, decision, reason, eid or None, quote, last['id'] if last else '', now()))
                log(conn, task_id, None, 'human_review', f'{cid} {"通过" if decision == "accept" else "不通过"}：{reason}')
            launch([task_id])
        return jsonify(ok=True), 202

    @app.post('/api/reset')
    def reset():
        if body().get('confirmation') != 'RESET_DEMO':
            raise ValueError('缺少演示重置确认')
        with lock:
            busy = require_idle()
            if busy:
                return busy
            seed()
            job.update(done=0, total=0, message='示例数据已恢复', error=None)
        return jsonify(ok=True)

    @app.get('/api/report')
    def report():
        lines = ['# AI4M 科研进度简报', '', f'生成时间：{now()}', '',
                 '> 本地演示数据；进度表示验收证据覆盖率，不代表实际工时或个人能力。', '',
                 '## 任务进展与判定依据', '']
        def safe(value):
            return str(value).replace('\n', ' ').replace('\r', ' ').replace('|', '｜').replace('<', '＜').replace('>', '＞')
        with db() as conn:
            for trow in conn.execute('SELECT id FROM tasks ORDER BY id').fetchall():
                t = get_task(conn, trow['id'])
                row = conn.execute('SELECT * FROM assessments WHERE task_id=? ORDER BY rowid DESC LIMIT 1', (t['id'],)).fetchone()
                if not row:
                    continue
                result = json.loads(row['result'])
                lines += [f'### {safe(t["student"])} · {safe(t["title"])}', '',
                          f'证据进度：{result["progress"]}%；自报：{result["reported_progress"]}%；状态：{STATUS[result["status"]]}；截止：{t["due"]}', '',
                          f'评审引擎：{"大模型" if result["engine"] == "llm" else "离线规则"}；评审记录：{row["id"]}', '']
                for c in result['criteria']:
                    lines.append(f'- {safe(c["title"])}（{c["weight"]}%）：{c["status"]}。{safe(c["reason"])}')
                    if c['evidence_id']:
                        lines.append(f'  - 证据 {c["evidence_id"]}：{safe(c["quote"])}')
                for issue in result['issues']:
                    lines.append(f'- 待办：{safe(issue["title"])} → {safe(issue["action"])}')
                lines.append('')
            closed = conn.execute('SELECT COUNT(*) FROM issues WHERE status="resolved"').fetchone()[0]
            lines += ['## 闭环记录', '', f'已关闭异常 {closed} 项；完整过程可在网页「智能体记录」查看。', '',
                      '## 方法边界', '', 'Token 用量不参与进度计算。引用校验不代表独立验证科研结果。新证据提交后旧人工复核失效并重新评估。']
        content = '\n'.join(lines)
        if request.args.get('download') == '1':
            return send_file(io.BytesIO(content.encode('utf-8-sig')), mimetype='text/markdown; charset=utf-8',
                             as_attachment=True, download_name='AI4M-progress-report.md')
        return jsonify(markdown=content)

    with db() as conn:
        empty = conn.execute('SELECT COUNT(*) FROM tasks').fetchone()[0] == 0
    if empty:
        seed()
    install_workspace(app, db, lock, launch, require_idle, log, now, uid)
    app.extensions['ai4m'] = {'evaluate': evaluate, 'db': db, 'job': job, 'lock': lock}
    return app


if __name__ == '__main__':
    create_app().run(host='127.0.0.1', port=int(os.environ.get('AI4M_PORT', '8765')), debug=False, threaded=True)
