import json
import re
from collections import deque

from flask import abort, g, jsonify

from access import require_roles, require_task
from web_input import body, integer, string


SHOP_AD = re.compile(r'(?:网店|店铺|电商).{0,16}(?:广告|宣传|推广|营销)|(?:广告|宣传|推广|营销).{0,16}(?:网店|店铺|电商)')


def purpose_hint(user_text, project_text):
    if SHOP_AD.search(user_text) and not re.search(r'电商|广告|营销|商业', project_text):
        return 'shop_ads'
    return None


def repeat_periods(conn, task_id, project_id, input_hash, first, last):
    calls = conn.execute('''SELECT id,called_at FROM usage WHERE task_id=? AND project_id=?
        AND input_hash=? AND called_at BETWEEN ? AND ? ORDER BY called_at,rowid''',
                         (task_id, project_id, input_hash, first - 299, last + 299))
    active = deque()
    periods = []
    for call in calls:
        while active and call['called_at'] - active[0]['called_at'] >= 300:
            active.popleft()
        active.append(call)
        if len(active) < 50:
            continue
        started, ended = active[0]['called_at'], call['called_at']
        if not periods or started > periods[-1]['end']:
            periods.append(dict(start=started, end=ended, peak=list(active)))
        else:
            period = periods[-1]
            period['end'] = ended
            if len(active) > len(period['peak']):
                period['peak'] = list(active)
    return periods


def capture_usage_alerts(conn, imported, log, now, uid):
    def record_alert(task_id, project_id, kind, key, message, usage_ids, period=None):
        ids = json.dumps(usage_ids)
        signature = ':'.join((kind, project_id, task_id, key))
        started, ended = (period['start'], period['end']) if period else (None, None)
        if period:
            overlapping = conn.execute('''SELECT id FROM usage_alerts WHERE repeat_group=?
                AND window_start<=? AND window_end>=?''', (signature, ended, started)).fetchone()
            if overlapping:
                conn.execute('UPDATE usage_alerts SET window_end=MAX(window_end,?) WHERE id=?',
                             (ended, overlapping['id']))
                return
            repeat_group, signature = signature, signature + f':{started}'
        else:
            repeat_group = None
        existing = conn.execute('SELECT record_ids FROM usage_alerts WHERE signature=?', (signature,)).fetchone()
        if existing:
            if existing['record_ids'] != ids:
                conn.execute("UPDATE usage_alerts SET record_ids=?,message=?,status='open',reason=NULL,reviewer=NULL,reviewed_at=NULL WHERE signature=?",
                             (ids, message, signature))
                log(conn, task_id, None, 'usage_alert', message)
            return
        conn.execute('''INSERT INTO usage_alerts
            (id,task_id,project_id,kind,signature,message,record_ids,status,created_at,repeat_group,window_start,window_end)
            VALUES (?,?,?,?,?,?,?,'open',?,?,?,?)''',
                     (uid('alert'), task_id, project_id, kind, signature, message, ids, now(), repeat_group, started, ended))
        log(conn, task_id, None, 'usage_alert', message)

    repeat_groups = {}
    experiments = {}
    projects = {}
    for item in imported:
        task_id, project_id = item['task_id'], item['project_id']
        if not project_id:
            continue
        projects.setdefault((task_id, project_id), []).append(item)
        if item['input_hash'] and item['called_at'] is not None:
            repeat_groups.setdefault((task_id, project_id, item['input_hash']), []).append(item['called_at'])
        if item['experiment_id']:
            experiments[item['experiment_id']] = (task_id, project_id)

    for (task_id, project_id, input_hash), times in repeat_groups.items():
        for period in repeat_periods(conn, task_id, project_id, input_hash, min(times), max(times)):
            peak = period['peak']
            if not any(period['start'] <= time <= period['end'] for time in times):
                continue
            record_alert(task_id, project_id, 'repeat', input_hash, f'5 分钟内同一输入出现 {len(peak)} 次',
                         [row['id'] for row in peak], period)

    for experiment_id, (task_id, project_id) in experiments.items():
        plan = conn.execute('SELECT * FROM experiments WHERE id=?', (experiment_id,)).fetchone()
        counts = conn.execute('SELECT COUNT(*) AS calls,COALESCE(SUM(tokens),0) AS used FROM usage WHERE experiment_id=?',
                              (experiment_id,)).fetchone()
        if counts['used'] > plan['budget'] or counts['calls'] > plan['expected_calls']:
            rows = conn.execute('SELECT id FROM usage WHERE experiment_id=? ORDER BY rowid DESC LIMIT 30', (experiment_id,))
            message = (f'「{plan["title"]}」已用 {counts["used"]:,} / {plan["budget"]:,} Token，'
                       f'调用 {counts["calls"]} / {plan["expected_calls"]} 次')
            record_alert(task_id, project_id, 'experiment_budget', experiment_id, message, [row['id'] for row in rows])

    for (task_id, project_id), items in projects.items():
        if not any(item['purpose_hint'] for item in items):
            continue
        rows = conn.execute('''SELECT id FROM usage WHERE task_id=? AND project_id=? AND purpose_hint='shop_ads'
            ORDER BY rowid DESC LIMIT 30''', (task_id, project_id)).fetchall()
        if len(rows) >= 3:
            record_alert(task_id, project_id, 'purpose', 'shop_ads', '多条成员请求涉及网店推广，请核对是否用于项目',
                         [row['id'] for row in rows])


def install_model_usage(app, db, lock, log, now, uid):
    with db() as conn:
        old_columns = {r['name'] for r in conn.execute('PRAGMA table_info(quota_requests)')}
        if 'decision_reason' in old_columns and 'client_id' not in old_columns:
            conn.execute('ALTER TABLE quota_requests RENAME TO research_quota_requests')
        conn.executescript('''
        CREATE TABLE IF NOT EXISTS experiments (
          id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
          project_id TEXT NOT NULL REFERENCES projects(id), title TEXT NOT NULL,
          budget INTEGER NOT NULL, expected_calls INTEGER NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS research_quota_requests (
          id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
          project_id TEXT NOT NULL REFERENCES projects(id), amount INTEGER NOT NULL, reason TEXT NOT NULL,
          status TEXT NOT NULL, decision_reason TEXT, reviewer TEXT,
          created_at TEXT NOT NULL, decided_at TEXT);
        CREATE TABLE IF NOT EXISTS usage_alerts (
          id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
          project_id TEXT NOT NULL REFERENCES projects(id), kind TEXT NOT NULL, signature TEXT NOT NULL UNIQUE,
          message TEXT NOT NULL, record_ids TEXT NOT NULL, status TEXT NOT NULL, reason TEXT,
          reviewer TEXT, created_at TEXT NOT NULL, reviewed_at TEXT);
        CREATE INDEX IF NOT EXISTS experiment_usage ON usage(experiment_id);
        CREATE INDEX IF NOT EXISTS usage_prompt_time ON usage(task_id, project_id, input_hash, called_at);
        ''')
        columns = {column['name'] for column in conn.execute('PRAGMA table_info(usage_alerts)')}
        for name, kind in (('repeat_group', 'TEXT'), ('window_start', 'INTEGER'), ('window_end', 'INTEGER')):
            if name not in columns:
                conn.execute(f'ALTER TABLE usage_alerts ADD COLUMN {name} {kind}')

    def assigned_task(conn, task_id, project_id=None):
        row = conn.execute('SELECT id,username FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not row:
            abort(404, '找不到任务')
        require_task(row)
        memberships = [r['project_id'] for r in conn.execute('SELECT project_id FROM allocations WHERE task_id=?', (task_id,))]
        if project_id is None and len(memberships) == 1:
            project_id = memberships[0]
        if project_id not in memberships:
            abort(409, '请明确选择该学生已加入的项目')
        return {**dict(row), 'project_id': project_id}

    def snapshot(conn, own_task, role):
        if role == 'admin':
            return dict(experiments=[], quota_requests=[], usage_alerts=[])
        where = 'WHERE r.task_id=?' if role == 'student' else ''
        params = (own_task,) if role == 'student' else ()

        def listed(table, extra=''):
            return [dict(row) for row in conn.execute(f'''SELECT r.*,t.student,p.name AS project_name {extra}
                FROM {table} r JOIN tasks t ON t.id=r.task_id JOIN projects p ON p.id=r.project_id
                {where} ORDER BY r.rowid DESC''', params)]

        extras = (', (SELECT COALESCE(SUM(tokens),0) FROM usage WHERE experiment_id=r.id) AS used'
                  ', (SELECT COUNT(*) FROM usage WHERE experiment_id=r.id) AS calls')
        alerts = listed('usage_alerts')
        for alert in alerts:
            ids = json.loads(alert.pop('record_ids'))[:30]
            values = ','.join('?' for _ in ids)
            alert['records'] = [dict(row) for row in conn.execute(f'''
                SELECT id,request_id,called_at,tokens,experiment_id,SUBSTR(input_text,1,400) AS input_excerpt
                FROM usage WHERE id IN ({values}) AND task_id=? AND project_id=? ORDER BY rowid DESC''',
                                                                 (*ids, alert['task_id'], alert['project_id']))]
        return dict(experiments=listed('experiments', extras), quota_requests=listed('research_quota_requests'), usage_alerts=alerts)

    @app.post('/api/experiments')
    @require_roles('student', 'mentor')
    def register_experiment():
        data = body()
        title = string(data, 'title', 2, 160)
        task_id = string(data, 'task_id', 1, 50)
        budget = integer(data.get('budget'), '实验预算', 1)
        calls = integer(data.get('expected_calls'), '预计调用次数', 1, 1_000_000)
        with lock, db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            task = assigned_task(conn, task_id, data.get('project_id'))
            existing = conn.execute('''SELECT id FROM experiments
                WHERE task_id=? AND project_id=? AND title=? AND budget=? AND expected_calls=?''',
                                    (task_id, task['project_id'], title, budget, calls)).fetchone()
            if existing:
                return jsonify(id=existing['id'], duplicate=True)
            experiment_id = uid('experiment')
            conn.execute('INSERT INTO experiments VALUES (?,?,?,?,?,?,?)',
                         (experiment_id, task_id, task['project_id'], title, budget, calls, now()))
            log(conn, task_id, None, 'experiment_registered', f'登记「{title}」，计划 {calls} 次调用，共 {budget:,} Token')
        return jsonify(id=experiment_id), 201

    @app.post('/api/quota-requests')
    @require_roles('student', 'mentor')
    def request_quota():
        data = body()
        task_id = string(data, 'task_id', 1, 50)
        amount = integer(data.get('amount'), '申请额度', 1)
        reason = string(data, 'reason', 2, 500)
        with lock, db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            task = assigned_task(conn, task_id, data.get('project_id'))
            existing = conn.execute('''SELECT id FROM research_quota_requests
                WHERE task_id=? AND project_id=? AND amount=? AND reason=? AND status='pending' ''',
                                    (task_id, task['project_id'], amount, reason)).fetchone()
            if existing:
                return jsonify(id=existing['id'], duplicate=True)
            request_id = uid('quota')
            conn.execute('''INSERT INTO research_quota_requests
                (id,task_id,project_id,amount,reason,status,created_at) VALUES (?,?,?,?,?,'pending',?)''',
                         (request_id, task_id, task['project_id'], amount, reason, now()))
            log(conn, task_id, None, 'quota_requested', f'申请追加 {amount:,} Token · {reason}')
        return jsonify(id=request_id), 201

    @app.post('/api/quota-requests/<request_id>')
    @require_roles('mentor')
    def decide_quota(request_id):
        data = body()
        decision, reason = string(data, 'decision', 5, 7), string(data, 'reason', 2, 500)
        if decision not in ('approve', 'reject'):
            raise ValueError('请选择批准或拒绝')
        status = 'approved' if decision == 'approve' else 'rejected'
        with lock, db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT * FROM research_quota_requests WHERE id=?', (request_id,)).fetchone()
            if not row:
                abort(404, '找不到额度申请')
            if row['status'] == status:
                return jsonify(ok=True)
            if row['status'] != 'pending':
                abort(409, '该申请已处理')
            if status == 'approved':
                task = assigned_task(conn, row['task_id'], row['project_id'])
                if task['project_id'] != row['project_id']:
                    abort(409, '项目分配已变化，请让组员重新申请')
                available = conn.execute('''SELECT budget-(SELECT COALESCE(SUM(quota),0) FROM allocations
                    WHERE project_id=projects.id) FROM projects WHERE id=?''', (row['project_id'],)).fetchone()[0]
                if available < row['amount']:
                    abort(409, f'项目额度不足，最多还能分配 {max(0, available):,} Token')
                conn.execute('UPDATE allocations SET quota=quota+? WHERE task_id=? AND project_id=?',
                             (row['amount'], row['task_id'], row['project_id']))
                conn.execute('UPDATE projects SET revision=revision+1 WHERE id=?', (row['project_id'],))
            conn.execute('UPDATE research_quota_requests SET status=?,decision_reason=?,reviewer=?,decided_at=? WHERE id=?',
                         (status, reason, g.actor['username'], now(), request_id))
            log(conn, row['task_id'], None, 'quota_' + status, f'{row["amount"]:,} Token · {reason}')
        return jsonify(ok=True)

    @app.post('/api/usage-alerts/<alert_id>')
    @require_roles('mentor')
    def decide_alert(alert_id):
        data = body()
        decision, reason = string(data, 'decision', 2, 20), string(data, 'reason', 2, 500)
        if decision not in ('normal', 'unrelated'):
            raise ValueError('请选择正常使用或用途不符')
        with lock, db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT * FROM usage_alerts WHERE id=?', (alert_id,)).fetchone()
            if not row:
                abort(404, '找不到用量提醒')
            conn.execute('UPDATE usage_alerts SET status=?,reason=?,reviewer=?,reviewed_at=? WHERE id=?',
                         (decision, reason, g.actor['username'], now(), alert_id))
            log(conn, row['task_id'], None, 'usage_reviewed', f'{alert_id} · {decision} · {reason}')
        return jsonify(ok=True)

    return snapshot
