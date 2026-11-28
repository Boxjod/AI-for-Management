import hashlib
import io
import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path

from flask import Flask, abort, g, jsonify, request, send_file
from werkzeug.exceptions import HTTPException

from access import install_access, require_roles, require_task
from collaboration import install_collaboration
from engine import ModelFailure, build_assessment, eligible_content, offline_assess, suggest_criteria, valid_quote
from seed import demo_tasks
from workspace import install_workspace
from upstream import install_upstream
from project_chat import install_project_chat
from progress import install_progress
from pipeline import install_pipeline_schema, install_pipeline
from gateway import install_gateway
from slides import SCRIPT_HASH
from verification import (QUALITY_CRITERION, compare_quality_rate, material_version, save_review,
                          submitted_quality_rate, verified_reviews)
from web_input import body, integer, string

ROOT = Path(__file__).resolve().parent
for line in (ROOT / '.env').read_text(encoding='utf-8-sig').splitlines() if (ROOT / '.env').exists() else []:
    if line.strip() and not line.lstrip().startswith('#') and '=' in line:
        key, value = line.split('=', 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))

STATUS = {'active': '进行中', 'complete': '已完成', 'blocked': '受阻', 'review': '待核验', 'overdue': '已逾期', 'pending': '待提交'}
CRITERION_STATUS = {'pass': '已核验', 'pending': '待核验', 'conflict': '需补证', 'missing': '待补交'}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def uid(prefix):
    return prefix + '-' + uuid.uuid4().hex[:12]


def encode(value):
    return json.dumps(value, ensure_ascii=False)


def create_app(db_path=None, *, simulation=None, simulation_clock=None, simulation_background=True):
    app = Flask(__name__, static_folder='static', static_url_path='')
    app.config['MAX_CONTENT_LENGTH'] = 1024 * 1024
    if simulation is None:
        simulation = os.environ.get('AI4M_SIMULATION', '1' if db_path is None and not os.environ.get('AI4M_DB') else '0') == '1'
    app.config['SIMULATION'] = simulation
    if simulation and db_path is None:
        dbfile = ROOT / 'data' / 'simulations' / (datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:8] + '.db')
    else:
        dbfile = Path(db_path or os.environ.get('AI4M_DB', ROOT / 'data' / 'ai4m.db'))
    if simulation and dbfile.exists() and dbfile.stat().st_size:
        raise ValueError('自动模拟需要新的独立数据库，不能覆盖已有工作空间。')
    app.config['DATABASE'] = str(dbfile)
    dbfile.parent.mkdir(parents=True, exist_ok=True)
    lock = threading.RLock()
    job = {'running': False, 'done': 0, 'total': 0, 'message': '等待巡检', 'error': None}
    pending_evaluations = set()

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
        migrations = {
            'usage': {'project_id': 'TEXT', 'task_id': 'TEXT', 'prompt_tokens': 'INTEGER',
                      'completion_tokens': 'INTEGER', 'input_text': 'TEXT', 'output_text': 'TEXT',
                      'request_id': 'TEXT', 'experiment_id': 'TEXT', 'called_at': 'INTEGER', 'input_hash': 'TEXT',
                      'purpose_hint': 'TEXT'},
            'evidence': {'eligible_text': 'TEXT', 'origin': 'TEXT', 'criterion_id': 'TEXT', 'quality_rate': 'TEXT'},
            'reviews': {'reviewer': 'TEXT', 'record_ref': 'TEXT', 'material_version': 'TEXT'},
        }
        for table, additions in migrations.items():
            columns = {r['name'] for r in conn.execute(f'PRAGMA table_info({table})')}
            for name, kind in additions.items():
                if name not in columns:
                    conn.execute(f'ALTER TABLE {table} ADD COLUMN {name} {kind}')
        conn.executescript('''
        CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, budget INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS allocations (task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
          project_id TEXT NOT NULL REFERENCES projects(id), quota INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS assessment_failures (
          task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
          run_id TEXT NOT NULL, message TEXT NOT NULL, snapshot TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS quality_runs (
          run_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
          data_version TEXT NOT NULL, passed INTEGER NOT NULL, total INTEGER NOT NULL, created_at TEXT NOT NULL);
        ''')
        if 'revision' not in {col['name'] for col in conn.execute('PRAGMA table_info(projects)')}:
            conn.execute('ALTER TABLE projects ADD COLUMN revision INTEGER NOT NULL DEFAULT 0')

    install_pipeline_schema(db)

    def log(conn, task_id, run_id, tool, message):
        conn.execute('INSERT INTO events VALUES (?,?,?,?,?,?)', (uid('event'), task_id, run_id, tool, message, now()))

    def get_task(conn, task_id):
        row = conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not row:
            raise ValueError('任务不存在')
        task = dict(row)
        task['criteria'] = json.loads(task['criteria'])
        return task

    def assessment_sources(conn, task_id):
        scoped = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_evidence_scope'").fetchone()
        evidence = [dict(row) for row in conn.execute('''SELECT e.* FROM evidence e JOIN project_evidence_scope s ON s.evidence_id=e.id
            WHERE e.task_id=? AND s.project_id IS NOT NULL ORDER BY e.rowid''' if scoped else
            'SELECT * FROM evidence WHERE task_id=? ORDER BY rowid', (task_id,))]
        usable = {item['id']: item for item in evidence if eligible_content(item).strip()}
        return evidence, usable, next(reversed(usable), '')

    def store_assessment(conn, task_id, run_id, result):
        conn.execute('INSERT INTO assessments VALUES (?,?,?,?)', (run_id, task_id, encode(result), now()))
        kinds = {p['kind'] for p in result['issues']}
        for old in conn.execute('SELECT * FROM issues WHERE task_id=? AND status="open"', (task_id,)).fetchall():
            if old['kind'] not in kinds:
                conn.execute('UPDATE issues SET status="resolved",resolved_at=? WHERE id=?', (now(), old['id']))
                log(conn, task_id, run_id, 'resolve_issue', '状态更新后关闭：' + old['title'])
        for issue in result['issues']:
            conn.execute('''INSERT INTO issues VALUES (?,?,?,?,?,'open',?,NULL)
              ON CONFLICT(task_id,kind) DO UPDATE SET title=excluded.title,action=excluded.action,status='open',resolved_at=NULL''',
                         (uid('issue'), task_id, issue['kind'], issue['title'], issue['action'], now()))
        log(conn, task_id, run_id, 'write_state', f'确认进度 {result["progress"]}%。当前 {len(kinds)} 项待办。')

    def rebuild_status(conn, task):
        task_id = task['id']
        evidence, usable, _ = assessment_sources(conn, task_id)
        row = conn.execute('SELECT result FROM assessments WHERE task_id=? ORDER BY rowid DESC LIMIT 1', (task_id,)).fetchone()
        previous = json.loads(row['result']) if row else {}
        if previous.get('verification_required'):
            suggestions = [item['suggestion'] for item in previous['criteria']]
            engine = previous['engine']
        else:
            suggestions, engine = offline_assess(task, evidence), 'offline'
        result = build_assessment(task, evidence, verified_reviews(conn, task_id, usable), suggestions, engine)
        store_assessment(conn, task_id, uid('run'), result)

    def evaluate(task_id, force_offline=False):
        force_offline = force_offline or simulation
        with db() as conn:
            task = get_task(conn, task_id)
            evidence, _, snapshot = assessment_sources(conn, task_id)
        run_id = uid('run')
        try:
            suggestions, engine = suggest_criteria(task, evidence, force_offline)
        except ModelFailure as exc:
            with lock, db() as conn:
                conn.execute('''INSERT INTO assessment_failures VALUES (?,?,?,?,?)
                    ON CONFLICT(task_id) DO UPDATE SET run_id=excluded.run_id,
                    message=excluded.message, snapshot=excluded.snapshot, created_at=excluded.created_at''',
                             (task_id, run_id, str(exc), snapshot, now()))
                log(conn, task_id, run_id, 'assessment_failed', str(exc))
            return None
        with lock, db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            evidence, usable, _ = assessment_sources(conn, task_id)
            result = build_assessment(task, evidence, verified_reviews(conn, task_id, usable), suggestions, engine)
            conn.execute('DELETE FROM assessment_failures WHERE task_id=?', (task_id,))
            log(conn, task_id, run_id, 'read_evidence', f'读取 {len(evidence)} 条材料和 {len(task["criteria"])} 项验收标准。')
            log(conn, task_id, run_id, 'assess_criteria', '生成在线模型建议。' if engine == 'llm' else '生成离线规则建议。')
            log(conn, task_id, run_id, 'validate_citations', '核对引文来源和已经确认的材料版本。')
            store_assessment(conn, task_id, run_id, result)
        if 'evaluate_projects' in app.extensions:
            app.extensions['evaluate_projects'](task_id, force_offline)
        return result

    def seed():
        with db() as conn:
            for table in ['quality_runs', 'reviews', 'events', 'issues', 'assessment_failures', 'assessments', 'evidence', 'usage', 'tasks']:
                conn.execute('DELETE FROM ' + table)
            for t in demo_tasks():
                if simulation:
                    t['due'] = str(datetime.now().date() + timedelta(days=3))
                conn.execute('INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?)',
                             tuple(t[k] for k in ['id', 'student', 'username', 'role', 'title', 'goal', 'due']) + (encode(t['criteria']),))
                if t['content'] and not simulation:
                    conn.execute('''INSERT INTO evidence
                        (id,task_id,title,content,source,reported_progress,blocker,created_at,fingerprint,request_id,origin)
                        VALUES (?,?,?,?,?,?,?,?,?,?,'sample')''',
                                 (uid('ev'), t['id'], '示例 · 阶段成果记录', t['content'], '内置虚构案例',
                                  t['reported'], t['blocker'], now(), 'seed-' + t['id'], 'seed-' + t['id']))
                if not simulation:
                    conn.execute('INSERT INTO usage (id,student,model,tokens,created_at,source,task_id) VALUES (?,?,?,?,?,?,?)',
                                 ('demo-' + t['id'], t['student'], '示例模型', t['tokens'], now(), '虚构演示', t['id']))
        if 'workspace_setup' in app.extensions:
            app.extensions['workspace_setup'](reset=True)
        if 'project_chat_scope_setup' in app.extensions:
            app.extensions['project_chat_scope_setup']()
        for t in demo_tasks():
            evaluate(t['id'], force_offline=True)

    def worker(ids):
        failures = 0
        try:
            for i, task_id in enumerate(ids):
                if evaluate(task_id) is None:
                    failures += 1
                with lock:
                    job.update(done=i + 1, message=f'已完成 {i + 1}/{len(ids)} 项评估')
            if failures:
                with lock:
                    job.update(error=f'{failures} 项评审未完成，已保留上次结果。请打开任务查看原因并重试。')
        except Exception:
            app.logger.exception('Assessment job failed')
            with lock:
                job.update(error='巡检执行失败，已保留原始记录；请检查服务日志并重试。')
        finally:
            with lock:
                job['running'] = False
                if pending_evaluations:
                    queued = sorted(pending_evaluations)
                    pending_evaluations.clear()
                    launch(queued)

    def launch(ids):
        # 调用方持有锁，确保评审期间材料版本保持稳定。
        job.update(running=True, done=0, total=len(ids), message='读取成果与验收标准…', error=None)
        threading.Thread(target=worker, args=(ids,), daemon=True).start()

    def queue_evaluation(ids):
        with lock:
            if job['running']:
                pending_evaluations.update(ids)
            else:
                launch(sorted(set(ids)))
    app.extensions['queue_evaluation'] = queue_evaluation

    def require_idle():
        if job['running']:
            return jsonify(error='智能体正在评估，请等待本次完成后再提交。'), 409
        return None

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
        if exc.code == 403 and g.get('actor'):
            with db() as conn:
                log(conn, None, None, 'access_denied', f'{g.actor["username"]} · {request.endpoint} · {exc.description}')
        return jsonify(error='请求体过大，最大 1 MB' if exc.code == 413 else exc.description), exc.code

    @app.get('/')
    def index():
        return app.send_static_file('index.html')

    @app.get('/api/student-proxy/download')
    def download_student_proxy():
        return send_file(ROOT / 'student_proxy.py',as_attachment=True,download_name='student_proxy.py')

    @app.get('/api/state')
    def state():
        with lock, db() as conn:
            conn.execute('BEGIN')
            actor = g.actor
            role = actor['role']
            owner = conn.execute('SELECT id FROM tasks WHERE username=?', (actor['username'],)).fetchone()
            own_task = owner['id'] if owner and role == 'student' else None
            criteria = 'WHERE id=?' if role == 'student' else 'WHERE 0' if role == 'admin' else ''
            tasks = []
            for row in conn.execute(f'SELECT id FROM tasks {criteria} ORDER BY id', (own_task,) if role == 'student' else ()).fetchall():
                t = get_task(conn, row['id'])
                a = conn.execute('SELECT * FROM assessments WHERE task_id=? ORDER BY rowid DESC LIMIT 1', (t['id'],)).fetchone()
                t['assessment'] = json.loads(a['result']) if a else None
                t['assessed_at'] = a['created_at'] if a else None
                t['run_id'] = a['id'] if a else None
                failure = conn.execute('SELECT * FROM assessment_failures WHERE task_id=?', (t['id'],)).fetchone()
                t['assessment_error'] = dict(failure) if failure else None
                records = [dict(item) for item in conn.execute('''SELECT id,task_id,title,content,source,reported_progress,blocker,
                    created_at,request_id,eligible_text,origin,criterion_id,quality_rate FROM evidence
                    WHERE task_id=? ORDER BY rowid''', (t['id'],))]
                reviews = verified_reviews(conn, t['id'], {item['id']: item for item in records if eligible_content(item).strip()})
                t['evidence'] = []
                for item in records:
                    checks = (by_evidence[item['id']] for by_evidence in reviews.values() if item['id'] in by_evidence)
                    item['reviews'] = [{k: check[k] for k in ('criterion_id', 'decision', 'reason', 'reviewer', 'record_ref')}
                                       for check in checks]
                    scope = conn.execute('SELECT project_id FROM project_evidence_scope WHERE evidence_id=?', (item['id'],)).fetchone()
                    item['project_id'] = scope['project_id'] if scope else None
                    item['eligible'] = bool(eligible_content(item))
                    item.pop('eligible_text')
                    t['evidence'].append(item)
                t['tokens'] = conn.execute('SELECT COALESCE(SUM(tokens),0) FROM usage WHERE task_id=?', (t['id'],)).fetchone()[0]
                tasks.append(t)
            issues = [dict(r) for r in conn.execute('SELECT issues.*,tasks.student,tasks.title AS task_title FROM issues JOIN tasks ON tasks.id=issues.task_id ORDER BY issues.rowid DESC')]
            events = [dict(r) for r in conn.execute('SELECT events.*,tasks.student FROM events LEFT JOIN tasks ON tasks.id=events.task_id ORDER BY events.rowid DESC LIMIT 120')]
            usage = [dict(r) for r in conn.execute('''SELECT task_id,student,model,SUM(tokens) AS tokens,source
                FROM usage GROUP BY task_id,student,model,source''')]
            workspace = app.extensions['workspace_state'](conn, own_task, role)
            collaboration = app.extensions['collaboration_state'](conn, own_task, role)
            simulation_state = app.extensions['simulation'].snapshot() if simulation and role == 'mentor' else {'enabled': False}
            if role != 'mentor':
                issues = [i for i in issues if own_task and i['task_id'] == own_task]
                events = [e for e in events if own_task and e['task_id'] == own_task]
                usage = [u for u in usage if own_task and u['task_id'] == own_task]
        with lock:
            job_snapshot = dict(job)
        return jsonify(tasks=tasks, issues=issues, events=events, usage=usage, job=job_snapshot,
                       actor=actor, **workspace, **collaboration,
                       simulation=simulation_state,
                       engine='offline' if simulation else os.environ.get('AI4M_ENGINE', 'offline'),
                       model_configured=not simulation and all(os.environ.get(k) for k in ['AI4M_BASE_URL', 'AI4M_API_KEY', 'AI4M_MODEL']),
                       server_time=now(), demo=True)

    @app.post('/api/run')
    @require_roles('mentor', 'student')
    def run():
        with lock:
            busy = require_idle()
            if busy:
                return busy
            data = body()
            with db() as conn:
                if data.get('task_id'):
                    task = get_task(conn, string(data, 'task_id', 1, 50))
                    require_task(task)
                    ids = [task['id']]
                elif g.actor['role'] == 'student':
                    ids = [r['id'] for r in conn.execute('SELECT id FROM tasks WHERE username=?', (g.actor['username'],))]
                else:
                    ids = [r['id'] for r in conn.execute('SELECT id FROM tasks')]
            launch(ids)
        return jsonify(ok=True), 202

    @app.post('/api/evidence')
    @require_roles('mentor', 'student')
    def submit():
        data = body()
        task_id = string(data, 'task_id', 1, 50)
        cid = string(data, 'criterion_id', 0, 50)
        title = string(data, 'title', 2, 120)
        content = string(data, 'content', 20, 6000)
        blocker = string(data, 'blocker', 0, 400)
        source = string(data, 'source', 1, 80)
        request_id = string(data, 'request_id', 8, 100)
        quality_rate = submitted_quality_rate(string(data, 'quality_rate', 0, 5))
        if quality_rate is not None and cid != QUALITY_CRITERION:
            raise ValueError('只有质量验证项可填实测通过率')
        reported = data.get('reported_progress')
        if 'reported_progress' in data and (type(reported) is not int or not 0 <= reported <= 100):
            raise ValueError('自报进度必须是 0–100 的整数')
        fields = [task_id, title, content, blocker, reported, source]
        if cid:
            fields.append(cid)
        if quality_rate is not None:
            fields.append(quality_rate)
        fingerprint = hashlib.sha256(encode(fields).encode()).hexdigest()
        with lock:
            with db() as conn:
                task = get_task(conn, task_id)
                require_task(task)
                memberships = [r['project_id'] for r in conn.execute('SELECT project_id FROM allocations WHERE task_id=?', (task_id,))]
                pid = data.get('project_id')
                if pid is None and len(memberships) == 1:
                    pid = memberships[0]
                if pid not in memberships:
                    raise ValueError('请为该学生的成果明确指定已分配的项目')
                membership = conn.execute('SELECT criteria FROM allocations WHERE task_id=? AND project_id=?', (task_id,pid)).fetchone()
                task['criteria'] = json.loads(membership['criteria'])
                fingerprint = hashlib.sha256(encode([*fields, pid]).encode()).hexdigest()
                if cid and cid not in {c['id'] for c in task['criteria']}:
                    raise ValueError('验收项不属于当前任务')
                existing = conn.execute('SELECT id,fingerprint FROM evidence WHERE request_id=? OR fingerprint=?', (request_id, fingerprint)).fetchone()
                if existing:
                    if existing['fingerprint'] != fingerprint:
                        raise ValueError('请求标识已用于其他内容')
                    return jsonify(ok=True, duplicate=True, evidence_id=existing['id'])
                busy = require_idle()
                if busy:
                    return busy
                count = conn.execute('''SELECT COUNT(*) FROM evidence WHERE task_id=? AND
                    (origin IN ('student','mentor') OR (origin IS NULL AND source NOT LIKE 'Token 日志自动读取%'))''',
                                     (task_id,)).fetchone()[0]
                if count >= 30:
                    raise ValueError('每项任务最多 30 条手动提交的成果')
                eid = uid('ev')
                conn.execute('''INSERT INTO evidence
                    (id,task_id,title,content,source,reported_progress,blocker,created_at,fingerprint,request_id,
                     origin,eligible_text,criterion_id,quality_rate)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                             (eid, task_id, title, content, source, reported, blocker, now(), fingerprint, request_id,
                              g.actor['role'], content, cid or None, quality_rate))
                log(conn, task_id, None, 'submit_evidence', f'{g.actor["username"]} 提交成果「{title}」')
                conn.execute('UPDATE project_evidence_scope SET project_id=? WHERE evidence_id=?', (pid,eid))
                rebuild_status(conn, get_task(conn, task_id))
            launch([task_id])
        return jsonify(ok=True, evidence_id=eid, duplicate=False), 202

    @app.post('/api/review')
    @require_roles('mentor')
    def review():
        data = body()
        task_id = string(data, 'task_id', 1, 50)
        cid = string(data, 'criterion_id', 1, 50)
        reason = string(data, 'reason', 8, 500)
        decision = string(data, 'decision', 1, 20)
        eid = string(data, 'evidence_id', 1, 50)
        if decision not in {'accept', 'reject'}:
            raise ValueError('复核决定无效')
        record_ref = string(data, 'record_ref', 0, 240)
        if decision == 'accept' and len(record_ref) < 2:
            raise ValueError('确认通过前，请填写核对过的原始记录')
        with lock, db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            task = get_task(conn, task_id)
            pid = data.get('project_id')
            if pid:
                membership = conn.execute('SELECT criteria FROM allocations WHERE task_id=? AND project_id=?', (task_id,pid)).fetchone()
                if not membership:
                    raise ValueError('学生不属于该项目')
                task['criteria'] = json.loads(membership['criteria'])
            if cid not in {c['id'] for c in task['criteria']}:
                raise ValueError('验收项不存在')
            _, usable, _ = assessment_sources(conn, task_id)
            item = usable.get(eid)
            if pid and not conn.execute('SELECT 1 FROM project_evidence_scope WHERE evidence_id=? AND project_id=?',(eid,pid)).fetchone():
                raise ValueError('引用的依据不属于该项目')
            if not item or item.get('criterion_id') not in (None, cid):
                raise ValueError('请选择属于当前验收项的材料')
            quote = eligible_content(item).strip().split('\n', 1)[0][:300]
            if decision == 'accept' and not valid_quote(item, quote):
                raise ValueError('通过验收必须绑定可查看原文的材料')
            reviewer = 'mentor'
            if save_review(conn, uid('review'), item, cid, decision, reason, quote, reviewer, record_ref, now()):
                log(conn, task_id, None, 'human_review', f'{reviewer} · {cid} · {decision} · {reason}')
                rebuild_status(conn, get_task(conn, task_id))
        app.extensions['evaluate_projects'](task_id, True)
        return jsonify(ok=True), 202

    @app.post('/api/quality-runs')
    @require_roles('quality_verifier')
    def verify_quality_run():
        data = body()
        task_id = string(data, 'task_id', 1, 50)
        eid = string(data, 'evidence_id', 1, 50)
        run_id = string(data, 'run_id', 2, 80)
        data_version = string(data, 'data_version', 1, 120)
        total = integer(data.get('total'), '校验总数', 1)
        passed = integer(data.get('passed'), '通过数', 0, total)
        if data_version != os.environ.get('AI4M_QUALITY_DATA_VERSION'):
            raise ValueError('原始记录的数据版本未获授权')
        with lock, db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            task = get_task(conn, task_id)
            if QUALITY_CRITERION not in {item['id'] for item in task['criteria']}:
                raise ValueError('该任务没有可自动核验的质量验证项')
            _, usable, _ = assessment_sources(conn, task_id)
            item = usable.get(eid)
            if not item or item.get('criterion_id') != QUALITY_CRITERION or item['source'] != run_id:
                raise ValueError('材料、验收项和原始运行编号不匹配')
            record = conn.execute('SELECT * FROM quality_runs WHERE run_id=?', (run_id,)).fetchone()
            fields = (task_id, data_version, passed, total)
            if record and tuple(record[key] for key in ('task_id', 'data_version', 'passed', 'total')) != fields:
                abort(409, '该运行编号已有原始记录')
            if not record:
                conn.execute('INSERT INTO quality_runs VALUES (?,?,?,?,?,?)', (run_id, *fields, now()))
            previous = conn.execute("""SELECT decision FROM reviews WHERE task_id=? AND criterion_id=?
                AND evidence_id=? AND reviewer='quality_verifier' AND record_ref=? AND material_version=?""",
                                    (task_id, QUALITY_CRITERION, eid, run_id, material_version(item))).fetchone()
            if previous:
                return jsonify(verified=previous['decision'] == 'accept', duplicate=True)
            matched, quote, reason = compare_quality_rate(eligible_content(item), item['quality_rate'], passed, total)
            save_review(conn, uid('review'), item, QUALITY_CRITERION, 'accept' if matched else 'reject',
                        reason, quote, g.actor['username'], run_id, now())
            log(conn, task_id, None, 'quality_verification', f'{run_id} · {reason}')
            rebuild_status(conn, task)
        app.extensions['evaluate_projects'](task_id, True)
        return jsonify(verified=matched, duplicate=False, message=reason)

    @app.post('/api/reset')
    @require_roles('mentor')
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
    @require_roles('mentor')
    def report():
        lines = ['# AI4M 科研进度简报', '', f'生成时间：{now()}', '',
                 '> 本地演示数据；进度表示验收证据覆盖率，不代表实际工时或个人能力。', '',
                 '## 任务进展与判定依据', '']
        def safe(value):
            return str(value).replace('\n', ' ').replace('\r', ' ').replace('|', '｜').replace('<', '＜').replace('>', '＞')
        with db() as conn:
            conn.execute('BEGIN')
            for trow in conn.execute('SELECT id FROM tasks ORDER BY id').fetchall():
                t = get_task(conn, trow['id'])
                row = conn.execute('SELECT * FROM assessments WHERE task_id=? ORDER BY rowid DESC LIMIT 1', (t['id'],)).fetchone()
                if not row:
                    continue
                result = json.loads(row['result'])
                failure = conn.execute('SELECT message FROM assessment_failures WHERE task_id=?', (t['id'],)).fetchone()
                lines += [f'### {safe(t["student"])} · {safe(t["title"])}', '',
                          f'确认进度 {result["progress"]}%。状态 {STATUS[result["status"]]}。截止 {t["due"]}。', '',
                          f'建议来源 {"大模型" if result["engine"] == "llm" else "离线规则"}。记录 {row["id"]}。', '']
                if failure:
                    lines.append(f'- 本次未能生成评审建议。{safe(failure["message"])}')
                for c in result['criteria']:
                    lines.append(f'- {safe(c["title"])}（{c["weight"]}%） · {CRITERION_STATUS[c["status"]]}。{safe(c["reason"])}')
                    if c['evidence_id']:
                        lines.append(f'  - 审核材料 {c["evidence_id"]} · {safe(c["quote"])}')
                    if c.get('record_ref'):
                        lines.append(f'  - 核对依据 {safe(c["record_ref"])}')
                for issue in result['issues']:
                    lines.append(f'- 待办：{safe(issue["title"])} → {safe(issue["action"])}')
                lines.append('')
            closed = conn.execute('SELECT COUNT(*) FROM issues WHERE status="resolved"').fetchone()[0]
            lines += ['## 闭环记录', '', f'已关闭异常 {closed} 项，过程见网页「分析运行记录」。', '',
                      '## 进度依据', '', '进度按已核验通过的验收项计算。核验记录绑定对应的材料版本。']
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
    install_upstream(app, db, now)
    install_project_chat(app, db, now)
    install_pipeline(app, db, now)
    from operations import install_operations
    install_operations(app, db, now)
    install_gateway(app, db, now)
    install_progress(app, db, lock, job, now)
    install_collaboration(app, db, lock, log, now, uid)
    install_access(app, db, dbfile)
    with db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        for row in conn.execute('SELECT id FROM tasks').fetchall():
            task_id = row['id']
            assessment = conn.execute('SELECT result FROM assessments WHERE task_id=? ORDER BY rowid DESC LIMIT 1',
                                      (task_id,)).fetchone()
            if not assessment or not json.loads(assessment['result']).get('verification_required'):
                task = get_task(conn, task_id)
                log(conn, task_id, None, 'verification_policy', '应用材料核验规则，旧评审记录保留供查阅。')
                rebuild_status(conn, task)
    for task_id in app.extensions['workspace_migrated_tasks']:
        evaluate(task_id, force_offline=True)
    with db() as conn:
        old_projects = {r['task_id'] for r in conn.execute('SELECT task_id,result FROM project_assessments') if not json.loads(r['result']).get('verification_required')}
    for task_id in old_projects:
        app.extensions['evaluate_projects'](task_id, True)
    app.extensions['ai4m'] = {'evaluate': evaluate, 'db': db, 'job': job, 'lock': lock}
    if simulation:
        from simulation import install_simulation
        options = {'background': simulation_background}
        if simulation_clock is not None:
            options['clock'] = simulation_clock
        install_simulation(app, db, lock, evaluate, **options)
    if os.environ.get('AI4M_AUTH_FILE'):
        from portal import install_portal
        install_portal(app, os.environ['AI4M_AUTH_FILE'])
    return app


if __name__ == '__main__':
    application=create_app()
    student_listener=None
    if os.environ.get('AI4M_GATEWAY_PORT'):
        from student_listener import start_student_listener
        student_listener=start_student_listener(application,os.environ.get('AI4M_GATEWAY_HOST','127.0.0.1'),int(os.environ['AI4M_GATEWAY_PORT']))
    try:
        application.run(host='127.0.0.1', port=int(os.environ.get('AI4M_PORT', '8765')), debug=False, threaded=True)
    finally:
        if student_listener:
            student_listener.shutdown()
            student_listener.server_close()
