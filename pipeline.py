"""Student identities, many-project membership, keys and directory attribution."""
import hashlib
import json
import ntpath
import posixpath
import re
import secrets
import uuid
from datetime import date, timedelta

from flask import jsonify, request


def install_pipeline_schema(db):
    with db() as conn:
        columns = {r['name']: r for r in conn.execute('PRAGMA table_info(allocations)')}
        if 'title' not in columns:
            conn.execute('DROP TRIGGER IF EXISTS scope_new_evidence')
            conn.executescript('''
                CREATE TABLE allocations_new (
                  task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                  project_id TEXT NOT NULL REFERENCES projects(id), quota INTEGER,
                  title TEXT NOT NULL, goal TEXT NOT NULL, criteria TEXT NOT NULL,
                  PRIMARY KEY(task_id,project_id));
                INSERT INTO allocations_new SELECT a.task_id,a.project_id,a.quota,t.title,t.goal,t.criteria
                  FROM allocations a JOIN tasks t ON t.id=a.task_id;
                DROP TABLE allocations;
                ALTER TABLE allocations_new RENAME TO allocations;
            ''')
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS student_settings (
              task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
              warning_quota INTEGER, active INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS student_keys (
              id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
              label TEXT NOT NULL, key_hash TEXT NOT NULL UNIQUE, prefix TEXT NOT NULL,
              created_at TEXT NOT NULL, revoked_at TEXT, last_used_at TEXT);
            CREATE TABLE IF NOT EXISTS directory_rules (
              id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
              project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
              category TEXT NOT NULL, directory TEXT NOT NULL, device_id TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL, UNIQUE(task_id,directory,device_id));
            CREATE TABLE IF NOT EXISTS project_assessments (
              task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
              project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
              result TEXT NOT NULL, created_at TEXT NOT NULL,
              PRIMARY KEY(task_id,project_id));
        ''')
        cols = {r['name'] for r in conn.execute('PRAGMA table_info(usage)')}
        for name, kind in [('category', "TEXT NOT NULL DEFAULT 'unassigned'"), ('working_directory', 'TEXT'),
                           ('session_id', 'TEXT'), ('device_id', 'TEXT'), ('api_key_id', 'TEXT'),
                           ('attribution_reason', 'TEXT'), ('accounting_status', "TEXT NOT NULL DEFAULT 'reported'")]:
            if name not in cols:
                conn.execute(f'ALTER TABLE usage ADD COLUMN {name} {kind}')
        conn.execute("UPDATE usage SET category='project',attribution_reason=COALESCE(attribution_reason,'历史项目归属') WHERE project_id IS NOT NULL")
        conn.execute('CREATE INDEX IF NOT EXISTS usage_student_sessions ON usage(task_id,device_id,session_id)')


def normalize_directory(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 1500 or any(ord(c) < 32 for c in value):
        raise ValueError('工作目录需为有效的绝对路径（最多 1500 字符）')
    value = value.strip()
    if re.match(r'^[A-Za-z]:[\\/]', value) or value.startswith(('\\\\','//')):
        normalized = ntpath.normpath(value).replace('\\', '/').casefold()
        if normalized.startswith('//') and len([p for p in normalized[2:].split('/') if p]) < 2:
            raise ValueError('UNC 工作目录必须包含服务器与共享名称')
        return normalized if re.fullmatch(r'[a-z]:/', normalized) else normalized.rstrip('/')
    if value.startswith('/'):
        return posixpath.normpath(value)
    raise ValueError('工作目录必须是绝对路径，如 D:/work/project 或 /home/student/project')


def metadata(data):
    cwd = data.get('working_directory', data.get('cwd'))
    cwd = normalize_directory(cwd) if cwd is not None and cwd != '' else None
    values = {'working_directory': cwd}
    for key in ('device_id', 'session_id'):
        value = data.get(key)
        value = None if value == '' else value
        if value is not None and (not isinstance(value, str) or len(value) > 160 or any(ord(c) < 32 for c in value)):
            raise ValueError(key + ' 必须是最多 160 字符的文本')
        values[key] = value
    return values


def attribute(conn, student_id, meta, explicit_project=None, legacy=False):
    memberships = {r['project_id'] for r in conn.execute('SELECT project_id FROM allocations WHERE task_id=?', (student_id,))}
    cwd = meta['working_directory']
    result = dict(project_id=None, category='unassigned', attribution_reason='缺少工作目录，待归属')
    if cwd:
        matching = []
        for rule in conn.execute('SELECT * FROM directory_rules WHERE task_id=?', (student_id,)):
            root = rule['directory']
            if rule['device_id'] and rule['device_id'] != meta['device_id']:
                continue
            if cwd == root or cwd.startswith(root.rstrip('/') + '/'):
                matching.append(rule)
        if matching:
            rule = max(matching, key=lambda r: (len(r['directory']), bool(r['device_id'])))
            if rule['category'] == 'project' and rule['project_id'] not in memberships:
                result['attribution_reason'] = '目录匹配项目，但学生已不在该项目，待归属'
            else:
                result = dict(project_id=rule['project_id'], category=rule['category'], attribution_reason='匹配工作目录：' + rule['directory'])
        else:
            result = dict(project_id=None, category='exploration', attribution_reason='已提供目录但未匹配项目规则，归为日常开发与探索')
    elif legacy and len(memberships) == 1 and not meta['session_id']:
        result = dict(project_id=next(iter(memberships)), category='project', attribution_reason='旧版日志按唯一项目归属（未提供目录）')
    if explicit_project is not None:
        if not isinstance(explicit_project, str) or explicit_project not in memberships:
            raise ValueError('日志指定的项目未分配给该学生')
        if cwd and result['project_id'] != explicit_project:
            raise ValueError('指定项目与工作目录归因不一致')
        if not cwd:
            result = dict(project_id=explicit_project, category='project', attribution_reason='日志明确指定已分配项目')
    return result


def pipeline_snapshot(conn, own_task=None, role="mentor"):
    where = "WHERE t.id=?" if role == "student" else ""
    params = (own_task,) if role == "student" else ()
    students = []
    for row in conn.execute(f'''SELECT t.id,t.student AS name,t.username,t.role,s.warning_quota,s.active
        FROM tasks t LEFT JOIN student_settings s ON s.task_id=t.id {where} ORDER BY t.rowid''', params):
        student = dict(row)
        student['active'] = student['active'] if student['active'] is not None else 1
        totals = {r['category']: r['tokens'] for r in conn.execute('SELECT category,SUM(tokens) AS tokens FROM usage WHERE task_id=? GROUP BY category', (row['id'],))}
        student.update(used=sum(totals.values()), project_tokens=totals.get('project', 0),
                       exploration_tokens=totals.get('exploration', 0), unassigned_tokens=totals.get('unassigned', 0))
        student['missing_usage_count'] = conn.execute("SELECT COUNT(*) FROM usage WHERE task_id=? AND accounting_status='missing'",(row['id'],)).fetchone()[0]
        student['projects'] = [dict(r) for r in conn.execute('SELECT project_id,title,quota FROM allocations WHERE task_id=?', (row['id'],))]
        student['keys'] = [dict(r) for r in conn.execute('SELECT id,label,prefix,created_at,revoked_at,last_used_at FROM student_keys WHERE task_id=? ORDER BY rowid DESC', (row['id'],))]
        students.append(student)
    sessions = [dict(r) for r in conn.execute(f'''SELECT u.task_id,t.student,u.device_id,u.session_id,u.working_directory,
        u.project_id,u.category,COUNT(*) AS requests,SUM(u.tokens) AS tokens,
        SUM(CASE WHEN u.accounting_status='missing' THEN 1 ELSE 0 END) AS missing_usage,
        MIN(u.created_at) AS started_at,MAX(u.created_at) AS updated_at
        FROM usage u LEFT JOIN tasks t ON t.id=u.task_id {where}
        GROUP BY u.task_id,u.device_id,u.session_id,u.working_directory,u.project_id,u.category
        ORDER BY MAX(u.rowid) DESC LIMIT 200''', params)]
    usage_where = 'WHERE task_id=?' if role == 'student' else ''
    totals = {r['category']: r['tokens'] for r in conn.execute(f'SELECT category,SUM(tokens) AS tokens FROM usage {usage_where} GROUP BY category',params)}
    return dict(students=students, sessions=sessions, directory_rules=[dict(r) for r in conn.execute(f'SELECT * FROM directory_rules {usage_where} ORDER BY rowid DESC',params)],
                attribution_totals={kind: totals.get(kind, 0) for kind in ('project', 'exploration', 'unassigned')},
                missing_usage_count=conn.execute("SELECT COUNT(*) FROM usage WHERE accounting_status='missing'" + (" AND task_id=?" if role == "student" else ""),params).fetchone()[0])


def install_pipeline(app, db, now):
    with db() as conn:
        conn.execute('INSERT OR IGNORE INTO student_settings(task_id) SELECT id FROM tasks')
    app.extensions['pipeline_snapshot'] = pipeline_snapshot

    def evaluate_projects(task_id, force_offline=False):
        from engine import assess, ModelFailure
        with db() as conn:
            original = conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
            if not original:
                return
            memberships = [dict(r) for r in conn.execute('SELECT * FROM allocations WHERE task_id=?', (task_id,))]
        for membership in memberships:
            task = {**dict(original), **{k: membership[k] for k in ('title','goal')}}
            task['criteria'] = json.loads(membership['criteria'])
            with db() as conn:
                evidence = [dict(r) for r in conn.execute('''SELECT e.* FROM evidence e
                    JOIN project_evidence_scope s ON s.evidence_id=e.id
                    WHERE e.task_id=? AND s.project_id=? ORDER BY e.rowid''', (task_id,membership['project_id']))]
                from engine import eligible_content
                from verification import verified_reviews
                reviews = verified_reviews(conn, task_id, {e['id']:e for e in evidence if eligible_content(e).strip()})
            try:
                result = assess(task,evidence,reviews,force_offline or app.config.get('SIMULATION', False) or not task['criteria'], preserve_on_error=True)
            except ModelFailure:
                continue
            if not task['criteria']:
                result.update(status='pending',summary='尚未设置本项目验收标准；用量与调用记录已归集。',progress=0)
            with db() as conn:
                current = conn.execute('SELECT * FROM allocations WHERE task_id=? AND project_id=?',(task_id,membership['project_id'])).fetchone()
                if not current or any(current[k]!=membership[k] for k in ('title','goal','criteria')):
                    continue
                conn.execute('''INSERT INTO project_assessments VALUES (?,?,?,?) ON CONFLICT(task_id,project_id)
                    DO UPDATE SET result=excluded.result,created_at=excluded.created_at''',
                    (task_id,membership['project_id'],json.dumps(result,ensure_ascii=False),now()))
    app.extensions['evaluate_projects'] = evaluate_projects
    with db() as conn:
        if not conn.execute('SELECT 1 FROM workspace_meta WHERE key="project_assessment_migration_v1"').fetchone():
            conn.execute('''INSERT OR IGNORE INTO project_assessments
                SELECT a.task_id,a.project_id,s.result,s.created_at FROM allocations a
                JOIN assessments s ON s.rowid=(SELECT MAX(rowid) FROM assessments WHERE task_id=a.task_id)
                WHERE (SELECT COUNT(*) FROM allocations b WHERE b.task_id=a.task_id)=1
                  AND a.criteria=(SELECT criteria FROM tasks WHERE id=a.task_id)''')
            conn.execute('INSERT INTO workspace_meta VALUES ("project_assessment_migration_v1","1")')

    def body():
        value = request.get_json(silent=True)
        if not isinstance(value, dict):
            raise ValueError('请提交 JSON 对象')
        return value

    def student(conn, sid):
        if not isinstance(sid,str) or not conn.execute('SELECT 1 FROM tasks WHERE id=?', (sid,)).fetchone():
            raise ValueError('学生不存在')

    @app.post('/api/students')
    def save_student():
        data = body()
        name, username, role = data.get('name', ''), data.get('username', ''), data.get('role', '')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError('学生姓名需为 1–80 字')
        if username in ('mentor','admin'):
            raise ValueError('该调用账号为平台保留账号')
        if not isinstance(username, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{2,80}', username):
            raise ValueError('调用账号需为 2–80 位字母、数字、点、下划线或横线')
        if not isinstance(role, str) or len(role) > 100:
            raise ValueError('角色说明最多 100 字')
        quota = data.get('warning_quota')
        if quota is not None and (type(quota) is not int or not 0 <= quota <= 10**12):
            raise ValueError('个人预警额度必须为空或非负整数')
        sid = data.get('id') or 'student-' + uuid.uuid4().hex[:12]
        if not isinstance(sid,str) or len(sid)>80:
            raise ValueError('学生标识无效')
        with db() as conn:
            if data.get('id'):
                student(conn, sid)
            if conn.execute('SELECT 1 FROM tasks WHERE username=? AND id<>?', (username, sid)).fetchone():
                raise ValueError('调用账号已存在')
            old = conn.execute('SELECT student FROM tasks WHERE id=?', (sid,)).fetchone()
            if old:
                conn.execute('UPDATE tasks SET student=?,username=?,role=? WHERE id=?', (name.strip(), username, role.strip(), sid))
                conn.execute('UPDATE usage SET student=? WHERE task_id=?', (name.strip(), sid))
            else:
                conn.execute('INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?)', (sid, name.strip(), username, role.strip(), '待分配项目任务', '', str(date.today() + timedelta(days=30)), '[]'))
            conn.execute('''INSERT INTO student_settings(task_id,warning_quota) VALUES (?,?)
                ON CONFLICT(task_id) DO UPDATE SET warning_quota=excluded.warning_quota''', (sid, quota))
        if 'sync_access_accounts' in app.extensions:
            with app.extensions['ai4m']['lock']:
                app.extensions['sync_access_accounts']()
        return jsonify(ok=True, id=sid)

    @app.post('/api/students/<student_id>/keys')
    def create_key(student_id):
        data = body()
        label = data.get('label', '学生调用 Key')
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80:
            raise ValueError('密钥名称需为 1–80 字')
        raw = 'sk-ai4m-' + secrets.token_urlsafe(32)
        key_id = uuid.uuid4().hex
        with db() as conn:
            student(conn, student_id)
            conn.execute('INSERT INTO student_keys VALUES (?,?,?,?,?,?,NULL,NULL)',
                         (key_id, student_id, label.strip(), hashlib.sha256(raw.encode()).hexdigest(), raw[:14] + '…', now()))
        return jsonify(id=key_id, api_key=raw, message='密钥仅显示一次，请复制保存。')

    @app.post('/api/student-keys/<key_id>/revoke')
    def revoke_key(key_id):
        body()
        with db() as conn:
            if not conn.execute('SELECT 1 FROM student_keys WHERE id=?', (key_id,)).fetchone():
                raise ValueError('密钥不存在')
            conn.execute('UPDATE student_keys SET revoked_at=COALESCE(revoked_at,?) WHERE id=?', (now(), key_id))
        return jsonify(ok=True)

    @app.post('/api/directory-rules')
    def save_rule():
        data = body()
        sid, pid = data.get('student_id'), data.get('project_id') or None
        category = data.get('category', 'project')
        if category not in ('project', 'exploration'):
            raise ValueError('目录归属类型无效')
        directory = normalize_directory(data.get('directory'))
        device = metadata({'device_id': data.get('device_id')})['device_id'] or ''
        with db() as conn:
            student(conn, sid)
            if category == 'project':
                if not conn.execute('SELECT 1 FROM allocations WHERE task_id=? AND project_id=?', (sid, pid)).fetchone():
                    raise ValueError('请先将学生加入该项目')
            else:
                pid = None
            existing = conn.execute('SELECT id FROM directory_rules WHERE task_id=? AND directory=? AND device_id=?', (sid, directory, device)).fetchone()
            rid = existing['id'] if existing else uuid.uuid4().hex
            conn.execute('''INSERT INTO directory_rules VALUES (?,?,?,?,?,?,?) ON CONFLICT(id)
                DO UPDATE SET project_id=excluded.project_id,category=excluded.category''', (rid, sid, pid, category, directory, device, now()))
        return jsonify(ok=True, id=rid, directory=directory)

    @app.post('/api/directory-rules/<rule_id>/remove')
    def remove_rule(rule_id):
        body()
        with db() as conn:
            conn.execute('DELETE FROM directory_rules WHERE id=?', (rule_id,))
        return jsonify(ok=True)

    @app.post('/api/attribution/preview')
    def preview():
        data = body()
        with db() as conn:
            student(conn, data.get('student_id'))
            meta = metadata(data)
            result = attribute(conn, data['student_id'], meta)
        return jsonify(**meta, **result)

    @app.post('/api/usage/<usage_id>/attribute')
    def correct_attribution(usage_id):
        data = body()
        category, pid = data.get('category'), data.get('project_id')
        if category not in ('project', 'exploration', 'unassigned'):
            raise ValueError('归属类型无效')
        reason = data.get('reason', '')
        if not isinstance(reason, str) or not 2 <= len(reason.strip()) <= 300:
            raise ValueError('请填写 2–300 字的修正原因')
        with db() as conn:
            row = conn.execute('SELECT * FROM usage WHERE id=?', (usage_id,)).fetchone()
            if not row:
                raise ValueError('调用记录不存在')
            if category == 'project' and not conn.execute('SELECT 1 FROM allocations WHERE task_id=? AND project_id=?', (row['task_id'], pid)).fetchone():
                raise ValueError('目标项目未分配给该学生')
            if category != 'project':
                pid = None
            conn.execute('UPDATE usage SET project_id=?,category=?,attribution_reason=? WHERE id=?', (pid, category, '管理员修正：' + reason.strip(), usage_id))
            conn.execute('UPDATE project_evidence_scope SET project_id=? WHERE evidence_id IN (SELECT id FROM evidence WHERE request_id=?)', (pid, usage_id))
            if pid and (row['input_text'] or row['output_text']) and not conn.execute('SELECT 1 FROM evidence WHERE request_id=?',(usage_id,)).fetchone():
                conn.execute('INSERT INTO evidence (id,task_id,title,content,source,reported_progress,blocker,created_at,fingerprint,request_id) VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (uuid.uuid4().hex,row['task_id'],'重新归属的调用',f"【调用输入】\n{row['input_text'] or ''}\n【模型输出】\n{row['output_text'] or ''}",
                     'Token 日志自动读取 · 管理员归属修正',None,'',now(),usage_id,usage_id))
            conn.execute('INSERT INTO events VALUES (?,?,?,?,?,?)', (uuid.uuid4().hex, row['task_id'], None, 'correct_attribution',
                f"调用 {usage_id} 归属由 {row['project_id'] or row['category']} 改为 {pid or category}：{reason.strip()}", now()))
        app.extensions['queue_evaluation']([row['task_id']])
        return jsonify(ok=True)
