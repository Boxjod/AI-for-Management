"""Project budgets and automatic extraction from model request/response logs."""
import hashlib
import json
import random
from datetime import datetime, timedelta, timezone

from flask import jsonify, request, make_response

from slides import render_slides

# Student activity heatmap window (26 weeks, GitHub-style).
ACTIVITY_DAYS = 182
# Fictional demo history per task: (chance of an active weekday, busiest-day size, trend toward today).
# Seeded like the rest of the demo data; it never touches token usage or assessment results.
DEMO_ACTIVITY = {'t1': (.72, 4, .2), 't2': (.55, 3, .6), 't3': (.62, 5, 0), 't4': (.45, 2, .8), 't5': (.68, 3, -.3), 't6': (.35, 2, .4)}


def utc_today():
    return datetime.now(timezone.utc).date()


def seed_activity_history(conn):
    conn.execute('DELETE FROM activity_history')
    today, rows = utc_today(), []
    for row in conn.execute('SELECT id FROM tasks ORDER BY id').fetchall():
        task_id = row[0]
        rate, busy, trend = DEMO_ACTIVITY.get(task_id, (.5, 3, 0))
        rng = random.Random('ai4m-activity-' + task_id)  # deterministic per task
        for offset in range(ACTIVITY_DAYS - 1, 0, -1):  # history ends yesterday; today comes from real records
            day = today - timedelta(days=offset)
            chance = rate * (1 + trend * (.5 - offset / ACTIVITY_DAYS)) * (.3 if day.weekday() >= 5 else 1)
            if rng.random() < chance:
                rows.append((task_id, day.isoformat(), 1 + int(rng.random() ** 2 * busy * 2)))
    conn.executemany('INSERT INTO activity_history VALUES (?,?,?)', rows)


def activity_snapshot(conn):
    """Daily activity per task: demo history plus real usage records, evidence and mentor reviews."""
    today = utc_today()
    start = (today - timedelta(days=ACTIVITY_DAYS - 1)).isoformat()
    by_task = {}
    queries = [
        'SELECT task_id, day, count FROM activity_history WHERE day >= ?',
        'SELECT task_id, substr(created_at,1,10) AS day, COUNT(*) FROM usage WHERE task_id IS NOT NULL AND substr(created_at,1,10) >= ? GROUP BY task_id, day',
        'SELECT task_id, substr(created_at,1,10) AS day, COUNT(*) FROM evidence WHERE substr(created_at,1,10) >= ? GROUP BY task_id, day',
        'SELECT task_id, substr(created_at,1,10) AS day, COUNT(*) FROM reviews WHERE substr(created_at,1,10) >= ? GROUP BY task_id, day',
    ]
    for sql in queries:
        for task_id, day, count in conn.execute(sql, (start,)).fetchall():
            days = by_task.setdefault(task_id, {})
            days[day] = days.get(day, 0) + count
    return dict(start=start, end=today.isoformat(), days=ACTIVITY_DAYS, by_task=by_task, includes_demo_history=True)


def install_workspace(app, db, lock, launch, require_idle, log, now, uid):
    def setup(reset=False):
        with db() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS workspace_meta (key TEXT PRIMARY KEY, value TEXT)')
            conn.execute('CREATE TABLE IF NOT EXISTS activity_history (task_id TEXT, day TEXT, count INTEGER, PRIMARY KEY (task_id, day))')
            initialized = conn.execute('SELECT 1 FROM workspace_meta WHERE key="initialized"').fetchone()
            if not initialized or reset or not conn.execute('SELECT 1 FROM activity_history LIMIT 1').fetchone():
                seed_activity_history(conn)
            if reset:
                conn.execute('DELETE FROM allocations')
                conn.execute('DELETE FROM projects')
            defaults = [
                ('p1', '校园知识库', '检索增强问答 · 数据清洗与基线复现', 400000),
                ('p2', '轻量模型实验', '模型微调 · 消融分析与效果评测', 300000),
                ('p3', '科研协作平台', '交互设计 · 项目工作台与数据服务', 300000),
            ]
            if not initialized or reset:
                conn.executemany('INSERT OR IGNORE INTO projects VALUES (?,?,?,?)', defaults)
                for tid, pid in [('t1', 'p1'), ('t2', 'p1'), ('t3', 'p2'), ('t6', 'p2'), ('t4', 'p3'), ('t5', 'p3')]:
                    if conn.execute('SELECT 1 FROM tasks WHERE id=?', (tid,)).fetchone():
                        conn.execute('INSERT OR IGNORE INTO allocations VALUES (?,?,?)', (tid, pid, 100000))
                conn.execute('INSERT OR REPLACE INTO workspace_meta VALUES ("initialized","1")')
            # Attribute existing historical usage without changing its content or totals.
            conn.execute('''UPDATE usage SET task_id=(SELECT id FROM tasks WHERE tasks.student=usage.student)
                            WHERE task_id IS NULL''')
            conn.execute('''UPDATE usage SET project_id=(SELECT project_id FROM allocations WHERE allocations.task_id=usage.task_id)
                            WHERE project_id IS NULL''')
    setup()
    app.extensions['workspace_setup'] = setup

    def snapshot(conn):
        allocations = [dict(r) for r in conn.execute('''SELECT allocations.*,
            (SELECT COALESCE(SUM(tokens),0) FROM usage WHERE usage.task_id=allocations.task_id
             AND usage.project_id=allocations.project_id) AS used FROM allocations ORDER BY task_id''')]
        projects = []
        for row in conn.execute('SELECT * FROM projects ORDER BY rowid'):
            p = dict(row)
            p['members'] = [a for a in allocations if a['project_id'] == p['id']]
            p['allocated'] = sum(a['quota'] for a in p['members'])
            p['used'] = conn.execute('SELECT COALESCE(SUM(tokens),0) FROM usage WHERE project_id=?', (p['id'],)).fetchone()[0]
            p['remaining'] = max(0, p['budget'] - p['used'])
            projects.append(p)
        records = [dict(r) for r in conn.execute('SELECT * FROM usage ORDER BY rowid DESC LIMIT 100')]
        totals = dict(conn.execute('''SELECT COUNT(*) AS requests,
            COALESCE(SUM(tokens),0) AS tokens,
            COALESCE(SUM(CASE WHEN COALESCE(input_text,'') != '' OR COALESCE(output_text,'') != '' THEN 1 ELSE 0 END),0) AS with_content
            FROM usage''').fetchone())
        return dict(projects=projects, allocations=allocations, records=records, usage_totals=totals,
                    activity=activity_snapshot(conn))
    app.extensions['workspace_state'] = snapshot

    def integer(value, label):
        if type(value) is not int or not 0 <= value <= 10**12:
            raise ValueError(label + '必须为 0–1 万亿的整数')
        return value

    @app.post('/api/projects')
    def save_project():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError('请提交项目对象')
        name, description = data.get('name'), data.get('description', '')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError('项目名称需为 1–80 个字符')
        if not isinstance(description, str) or len(description) > 300:
            raise ValueError('项目简介最多 300 字')
        budget = integer(data.get('budget'), '项目额度')
        members = data.get('members', [])
        if not isinstance(members, list) or any(not isinstance(m, dict) for m in members):
            raise ValueError('成员分配格式无效')
        ids = [m.get('task_id') for m in members]
        if any(not isinstance(t, str) for t in ids) or len(set(ids)) != len(ids):
            raise ValueError('成员无效或重复')
        quotas = [integer(m.get('quota'), '学生额度') for m in members]
        if sum(quotas) > budget:
            raise ValueError('学生额度之和不能超过项目总额度')
        pid = data.get('id') or uid('project')
        if not isinstance(pid, str) or len(pid) > 80:
            raise ValueError('项目标识无效')
        with lock, db() as conn:
            if data.get('id') and not conn.execute('SELECT 1 FROM projects WHERE id=?', (pid,)).fetchone():
                raise ValueError('项目不存在')
            for tid in ids:
                if not conn.execute('SELECT 1 FROM tasks WHERE id=?', (tid,)).fetchone():
                    raise ValueError('学生不存在')
                assigned = conn.execute('SELECT project_id FROM allocations WHERE task_id=?', (tid,)).fetchone()
                if assigned and assigned['project_id'] != pid:
                    raise ValueError('该学生已在其他项目，请先在原项目中取消分配')
            conn.execute('''INSERT INTO projects VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,description=excluded.description,budget=excluded.budget''',
                         (pid, name.strip(), description.strip(), budget))
            conn.execute('DELETE FROM allocations WHERE project_id=?', (pid,))
            conn.executemany('INSERT INTO allocations VALUES (?,?,?)', [(tid, pid, q) for tid, q in zip(ids, quotas)])
            log(conn, None, None, 'allocate_tokens', f'{name.strip()}：分配 {len(ids)} 位学生，总额度 {budget:,} Token。')
        return jsonify(ok=True, id=pid)

    def transcript(record):
        input_text, output_text = record.get('input', ''), record.get('output', '')
        if 'messages' in record:
            messages = record['messages']
            if not isinstance(messages, list) or any(not isinstance(m, dict) or
                    m.get('role') not in {'system', 'developer', 'user', 'assistant', 'tool'} or
                    not isinstance(m.get('content'), str) for m in messages):
                raise ValueError('messages 需包含有效 role 和文本 content')
            input_text = '\n'.join(f"{m['role']}: {m['content']}" for m in messages)
        if 'choices' in record:
            try:
                output_text = record['choices'][0]['message']['content']
            except (TypeError, IndexError, KeyError):
                raise ValueError('choices 格式无效') from None
        if not isinstance(input_text, str) or not isinstance(output_text, str):
            raise ValueError('input / output 必须是文本')
        if len(input_text) + len(output_text) > 30000:
            raise ValueError('单次输入输出正文最多 30000 字')
        return input_text.strip(), output_text.strip()

    @app.post('/api/usage/import')
    @app.post('/api/usage/ingest')
    def ingest():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError('请提交日志对象')
        records, namespace = data.get('records'), data.get('namespace')
        if not isinstance(records, list) or len(records) > 1000:
            raise ValueError('records 必须是数组，最多 1000 条')
        if not isinstance(namespace, str) or not 1 <= len(namespace.strip()) <= 80:
            raise ValueError('namespace 需为 1–80 个字符')
        accepted = duplicates = skipped = extracted = 0
        affected = set()
        with lock:
            busy = require_idle()
            if busy:
                return busy
            with db() as conn:
                users = {r['username']: dict(r) for r in conn.execute('''SELECT tasks.id,tasks.student,tasks.username,allocations.project_id
                    FROM tasks LEFT JOIN allocations ON tasks.id=allocations.task_id''')}
                for record in records:
                    if not isinstance(record, dict):
                        raise ValueError('日志条目必须为对象')
                    if record.get('type') != 2:
                        skipped += 1
                        continue
                    username = record.get('username')
                    if not isinstance(username, str) or username not in users:
                        raise ValueError('日志 username 未匹配学生账号')
                    user = users[username]
                    if not user['project_id']:
                        raise ValueError('请先给学生分配项目')
                    if record.get('project_id', user['project_id']) != user['project_id']:
                        raise ValueError('日志项目与学生当前分配不一致')
                    prompt = integer(record.get('prompt_tokens'), '输入 Token')
                    completion = integer(record.get('completion_tokens'), '输出 Token')
                    rid, model = record.get('request_id'), record.get('model_name', 'unknown')
                    if not isinstance(rid, str) or not 1 <= len(rid) <= 200:
                        raise ValueError('每条日志需提供稳定的 request_id')
                    if not isinstance(model, str) or not 1 <= len(model) <= 100:
                        raise ValueError('model_name 无效')
                    input_text, output_text = transcript(record)
                    entry_id = 'import-' + hashlib.sha256(json.dumps([namespace.strip(), rid]).encode()).hexdigest()
                    old = conn.execute('SELECT * FROM usage WHERE id=?', (entry_id,)).fetchone()
                    legacy_id = 'import-' + hashlib.sha256((namespace.strip() + ':' + rid).encode()).hexdigest()
                    legacy = conn.execute('SELECT * FROM usage WHERE id=?', (legacy_id,)).fetchone()
                    if not old and legacy:
                        if (legacy['student'], legacy['model'], legacy['tokens']) != (user['student'], model, prompt + completion):
                            raise ValueError('历史 request_id 已用于其他记录')
                        # An old usage-only log can be enriched with its conversation without double billing.
                        conn.execute('DELETE FROM usage WHERE id=?', (legacy_id,))
                    if old:
                        if (old['student'], old['model'], old['prompt_tokens'], old['completion_tokens'], old['input_text'], old['output_text']) != (
                                user['student'], model, prompt, completion, input_text, output_text):
                            raise ValueError('同一 request_id 的内容发生变化，已拒绝覆盖')
                        duplicates += 1
                        continue
                    conn.execute('DELETE FROM usage WHERE student=? AND source="虚构演示"', (user['student'],))
                    conn.execute('''INSERT INTO usage (id,student,model,tokens,created_at,source,project_id,task_id,
                        prompt_tokens,completion_tokens,input_text,output_text,request_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                        (entry_id, user['student'], model, prompt + completion, now(), '导入 · ' + namespace.strip(),
                         user['project_id'], user['id'], prompt, completion, input_text, output_text, rid))
                    accepted += 1
                    if input_text or output_text:
                        content = f'【调用输入】\n{input_text}\n【模型输出】\n{output_text}'
                        conn.execute('INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?)',
                            (uid('ev'), user['id'], '调用记录 · ' + rid[:80], content,
                             'Token 日志自动读取 · ' + namespace.strip(), None, '', now(), entry_id, entry_id))
                        affected.add(user['id'])
                        extracted += 1
                        log(conn, user['id'], None, 'extract_usage', f'自动读取调用 {rid} 的输入输出，关联任务并等待分析。')
                log(conn, None, None, 'import_usage', f'接收 {accepted} 条调用，重复 {duplicates} 条；{extracted} 条含正文，自动触发分析。')
            if affected:
                launch(sorted(affected))
        return jsonify(ok=True, accepted=accepted, duplicates=duplicates, skipped=skipped, extracted=extracted), 202 if affected else 200

    @app.get('/api/report/slides')
    def slides():
        with db() as conn:
            data = snapshot(conn)
            tasks = []
            for row in conn.execute('SELECT * FROM tasks ORDER BY id'):
                t = dict(row)
                assessment = conn.execute('SELECT result FROM assessments WHERE task_id=? ORDER BY rowid DESC LIMIT 1', (t['id'],)).fetchone()
                t['assessment'] = json.loads(assessment['result']) if assessment else None
                tasks.append(t)
            data['tasks'] = tasks
        lang = request.args.get('lang') if request.args.get('lang') in ('zh', 'en') else 'zh'
        theme = request.args.get('theme') if request.args.get('theme') in ('dark', 'light') else 'dark'
        html = render_slides(data, now(), os_engine(), lang=lang, theme=theme)
        response = make_response(html)
        response.headers['Content-Type'] = 'text/html; charset=utf-8'
        if request.args.get('download') == '1':
            response.headers['Content-Disposition'] = 'attachment; filename="AI4M-meeting.html"'
        return response

    def os_engine():
        import os
        return os.environ.get('AI4M_ENGINE', 'offline')

