import hashlib
import json
from datetime import datetime, timedelta, timezone

from flask import abort, jsonify, request, make_response

from access import require_roles
from model_usage import capture_usage_alerts, install_model_usage, purpose_hint
from slides import render_slides
from web_input import integer

ACTIVITY_DAYS = 182


def activity_snapshot(conn, own_task, role):
    today = datetime.now(timezone.utc).date()
    start = (today - timedelta(days=ACTIVITY_DAYS - 1)).isoformat()
    end = today.isoformat()
    result = dict(start=start, end=end, days=ACTIVITY_DAYS, by_task={})
    if role == 'admin' or (role == 'student' and not own_task):
        return result
    task_filter = 'AND task_id=?' if role == 'student' else ''
    params = (start, end, own_task) if role == 'student' else (start, end)
    sources = {
        'usage': "AND source != '虚构演示'",
        'evidence': "AND COALESCE(origin, '') != 'sample' AND source != '内置虚构案例'",
        'reviews': '',
    }
    by_task = result['by_task']
    for table, record_filter in sources.items():
        for task_id, day, count in conn.execute(f'''SELECT task_id, substr(created_at,1,10) AS day, COUNT(*)
                FROM {table} WHERE task_id IS NOT NULL AND substr(created_at,1,10) BETWEEN ? AND ?
                {task_filter} {record_filter} GROUP BY task_id, day''', params):
            days = by_task.setdefault(task_id, {})
            days[day] = days.get(day, 0) + count
    return result


def install_workspace(app, db, lock, launch, require_idle, log, now, uid):
    model_usage_state = install_model_usage(app, db, lock, log, now, uid)

    def setup(reset=False):
        with db() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS workspace_meta (key TEXT PRIMARY KEY, value TEXT)')
            initialized = conn.execute('SELECT 1 FROM workspace_meta WHERE key="initialized"').fetchone()
            if reset:
                conn.execute('DELETE FROM allocations')
                conn.execute('DELETE FROM projects')
            defaults = [
                ('p1', '校园知识库', '检索增强问答 · 数据清洗与基线复现', 400000),
                ('p2', '轻量模型实验', '模型微调 · 消融分析与效果评测', 300000),
                ('p3', '科研协作平台', '交互设计 · 项目工作台与数据服务', 300000),
            ]
            if not initialized or reset:
                conn.executemany('INSERT OR IGNORE INTO projects (id,name,description,budget) VALUES (?,?,?,?)', defaults)
                for tid, pid in [('t1', 'p1'), ('t2', 'p1'), ('t3', 'p2'), ('t6', 'p2'), ('t4', 'p3'), ('t5', 'p3')]:
                    if conn.execute('SELECT 1 FROM tasks WHERE id=?', (tid,)).fetchone():
                        conn.execute('INSERT OR IGNORE INTO allocations VALUES (?,?,?)', (tid, pid, 100000))
                conn.execute('INSERT OR REPLACE INTO workspace_meta VALUES ("initialized","1")')
            # Attribute existing historical usage without changing its content or totals.
            conn.execute('''UPDATE usage SET task_id=(SELECT id FROM tasks WHERE tasks.student=usage.student)
                            WHERE task_id IS NULL AND (SELECT COUNT(*) FROM tasks WHERE tasks.student=usage.student)=1''')
            conn.execute('''UPDATE usage SET project_id=(SELECT project_id FROM allocations WHERE allocations.task_id=usage.task_id)
                            WHERE project_id IS NULL''')
    setup()
    app.extensions['workspace_setup'] = setup

    def snapshot(conn, own_task=None, role='mentor'):
        if role == 'admin':
            return dict(projects=[], allocations=[], records=[], usage_totals=dict(requests=0, tokens=0, with_content=0),
                        activity=activity_snapshot(conn, own_task, role),
                        **model_usage_state(conn, own_task, role))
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
        where = 'WHERE task_id=?' if role == 'student' else ''
        params = (own_task,) if role == 'student' else ()
        records = [dict(r) for r in conn.execute(f'SELECT * FROM usage {where} ORDER BY rowid DESC LIMIT 100', params)]
        totals = dict(conn.execute(f'''SELECT COUNT(*) AS requests,
            COALESCE(SUM(tokens),0) AS tokens,
            COALESCE(SUM(CASE WHEN COALESCE(input_text,'') != '' OR COALESCE(output_text,'') != '' THEN 1 ELSE 0 END),0) AS with_content
            FROM usage {where}''', params).fetchone())
        if role == 'student':
            allocations = [a for a in allocations if a['task_id'] == own_task]
            projects = [p for p in projects if any(a['project_id'] == p['id'] for a in allocations)]
            for project in projects:
                project['members'] = [member for member in project['members'] if member['task_id'] == own_task]
        return dict(projects=projects, allocations=allocations, records=records, usage_totals=totals,
                    activity=activity_snapshot(conn, own_task, role),
                    **model_usage_state(conn, own_task, role))
    app.extensions['workspace_state'] = snapshot

    @app.post('/api/projects')
    @require_roles('mentor')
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
            conn.execute('BEGIN IMMEDIATE')
            if data.get('id'):
                previous = conn.execute('SELECT revision FROM projects WHERE id=?', (pid,)).fetchone()
                if not previous:
                    raise ValueError('项目不存在')
                if integer(data.get('revision'), '项目版本') != previous['revision']:
                    abort(409, '项目额度已经变化，请重新打开编辑窗口')
            for tid in ids:
                if not conn.execute('SELECT 1 FROM tasks WHERE id=?', (tid,)).fetchone():
                    raise ValueError('学生不存在')
                assigned = conn.execute('SELECT project_id FROM allocations WHERE task_id=?', (tid,)).fetchone()
                if assigned and assigned['project_id'] != pid:
                    raise ValueError('该学生已在其他项目，请先在原项目中取消分配')
            conn.execute('''INSERT INTO projects (id,name,description,budget) VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,description=excluded.description,budget=excluded.budget,revision=projects.revision+1''',
                         (pid, name.strip(), description.strip(), budget))
            conn.execute('DELETE FROM allocations WHERE project_id=?', (pid,))
            conn.executemany('INSERT INTO allocations VALUES (?,?,?)', [(tid, pid, q) for tid, q in zip(ids, quotas)])
            log(conn, None, None, 'allocate_tokens', f'{name.strip()}：分配 {len(ids)} 位学生，总额度 {budget:,} Token。')
        return jsonify(ok=True, id=pid)

    def transcript(record):
        input_text, output_text = record.get('input', ''), record.get('output', '')
        user_text = input_text
        if 'messages' in record:
            messages = record['messages']
            if not isinstance(messages, list) or any(not isinstance(m, dict) or
                    m.get('role') not in ('system', 'developer', 'user', 'assistant', 'tool') or
                    not isinstance(m.get('content'), str) for m in messages):
                raise ValueError('messages 需包含有效 role 和文本 content')
            input_text = '\n'.join(f"{m['role']}: {m['content']}" for m in messages)
            user_text = '\n'.join(m['content'] for m in messages if m['role'] == 'user')
        if 'choices' in record:
            try:
                output_text = record['choices'][0]['message']['content']
            except (TypeError, IndexError, KeyError):
                raise ValueError('choices 格式无效') from None
        if not isinstance(input_text, str) or not isinstance(output_text, str):
            raise ValueError('input / output 必须是文本')
        if len(input_text) + len(output_text) > 30000:
            raise ValueError('单次输入输出正文最多 30000 字')
        return input_text.strip(), output_text.strip(), user_text.strip()

    def call_time(value):
        if value is None:
            return None
        if isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value)
                if parsed.tzinfo is None:
                    raise ValueError()
                value = int(parsed.timestamp())
            except (ValueError, OverflowError, OSError):
                raise ValueError('created_at 需为 Unix 秒或带时区的 ISO 日期时间') from None
        return integer(value, 'created_at 调用时间', 0, 253402300799)

    def usage_record(conn, record, users, namespace):
        if not isinstance(record, dict):
            raise ValueError('日志条目必须为对象')
        if type(record.get('type')) is not int:
            raise ValueError('type 必须为整数')
        if record['type'] != 2:
            return None
        username = record.get('username')
        if not isinstance(username, str) or username not in users:
            raise ValueError('username 缺失或未匹配学生账号')
        user = users[username]
        project_id = user['project_id']
        if not project_id:
            raise ValueError('请先给学生分配项目')
        if record.get('project_id', project_id) != project_id:
            raise ValueError('project_id 与学生当前分配不一致')
        prompt = integer(record.get('prompt_tokens'), 'prompt_tokens 输入 Token')
        completion = integer(record.get('completion_tokens'), 'completion_tokens 输出 Token')
        rid, model = record.get('request_id'), record.get('model_name', 'unknown')
        if not isinstance(rid, str) or not 1 <= len(rid) <= 200:
            raise ValueError('每条日志需提供稳定的 request_id')
        if not isinstance(model, str) or not 1 <= len(model) <= 100:
            raise ValueError('model_name 无效')
        input_text, output_text, user_text = transcript(record)
        called_at = call_time(record.get('created_at'))
        experiment_id = record.get('experiment_id')
        if experiment_id is not None:
            if not isinstance(experiment_id, str) or not experiment_id or not conn.execute(
                    'SELECT 1 FROM experiments WHERE id=? AND task_id=? AND project_id=?',
                    (experiment_id, user['id'], project_id)).fetchone():
                raise ValueError('experiment_id 未匹配成员在本项目登记的实验')
        stable_key = json.dumps([namespace, rid])
        entry_id = 'import-' + hashlib.sha256(stable_key.encode()).hexdigest()
        input_hash = hashlib.sha256(' '.join(user_text.split()).encode()).hexdigest() if user_text else None
        hint = purpose_hint(user_text, user['project_text'])
        return dict(id=entry_id, request_id=rid, student=user['student'], task_id=user['id'], project_id=project_id,
                    model=model, tokens=prompt + completion, prompt_tokens=prompt, completion_tokens=completion,
                    input_text=input_text, output_text=output_text, user_text=user_text,
                    experiment_id=experiment_id, called_at=called_at, input_hash=input_hash, purpose_hint=hint)

    def save_usage(conn, item, namespace):
        old = conn.execute('SELECT * FROM usage WHERE id=?', (item['id'],)).fetchone()
        if old:
            fields = ('student', 'model', 'prompt_tokens', 'completion_tokens', 'input_text', 'output_text')
            if any(old[key] != item[key] for key in fields):
                raise ValueError('同一 request_id 的内容发生变化，已拒绝覆盖')
            metadata = ('experiment_id', 'called_at', 'input_hash', 'purpose_hint')
            incoming = {key: item[key] for key in metadata if item[key] is not None and old[key] is None}
            for key in ('experiment_id', 'called_at'):
                if item[key] is not None and old[key] not in (None, item[key]):
                    raise ValueError(f'同一 request_id 的 {key} 发生变化，已拒绝覆盖')
            if incoming:
                if old['task_id'] != item['task_id'] or old['project_id'] != item['project_id']:
                    raise ValueError('只能为原项目的调用补录时间和实验编号')
                item.update({key: incoming.get(key, old[key]) for key in metadata})
                conn.execute('''UPDATE usage SET experiment_id=:experiment_id,called_at=:called_at,
                    input_hash=:input_hash,purpose_hint=:purpose_hint WHERE id=:id''', item)
            repaired = conn.execute('''UPDATE evidence SET eligible_text=?,origin='call'
                WHERE request_id=? AND eligible_text IS NULL AND NOT EXISTS (
                  SELECT 1 FROM reviews WHERE evidence_id=evidence.id AND material_version IS NOT NULL
                )''', (item['user_text'], item['id'])).rowcount
            return False, bool(repaired and item['user_text']), bool(incoming)
        legacy_id = 'import-' + hashlib.sha256((namespace + ':' + item['request_id']).encode()).hexdigest()
        legacy = conn.execute('SELECT * FROM usage WHERE id=?', (legacy_id,)).fetchone()
        if legacy:
            if any(legacy[key] != item[key] for key in ('student', 'model', 'tokens')):
                raise ValueError('历史 request_id 已用于其他记录')
            conn.execute('DELETE FROM usage WHERE id=?', (legacy_id,))
        conn.execute('DELETE FROM usage WHERE task_id=? AND source="虚构演示"', (item['task_id'],))
        conn.execute('''INSERT INTO usage (id,student,model,tokens,created_at,source,project_id,task_id,
            prompt_tokens,completion_tokens,input_text,output_text,request_id,experiment_id,called_at,input_hash,purpose_hint)
            VALUES (:id,:student,:model,:tokens,:created_at,:source,:project_id,:task_id,
            :prompt_tokens,:completion_tokens,:input_text,:output_text,:request_id,:experiment_id,:called_at,:input_hash,:purpose_hint)''',
                     {**item, 'created_at': now(), 'source': '导入 · ' + namespace})
        if not (item['input_text'] or item['output_text']):
            return True, False, False
        content = f'【调用输入】\n{item["input_text"]}\n【模型输出】\n{item["output_text"]}'
        conn.execute('''INSERT INTO evidence
            (id,task_id,title,content,source,reported_progress,blocker,created_at,fingerprint,request_id,origin,eligible_text)
            VALUES (?,?,?,?,?,NULL,'',?,?,?,'call',?)''',
                     (uid('ev'), item['task_id'], '调用记录 · ' + item['request_id'][:80], content,
                      'Token 日志自动读取 · ' + namespace, now(), item['id'], item['id'], item['user_text']))
        log(conn, item['task_id'], None, 'extract_usage', f'保存调用 {item["request_id"]} 的输入输出。')
        return True, bool(item['user_text']), False

    @app.post('/api/usage/import')
    @app.post('/api/usage/ingest')
    @require_roles('mentor', 'collector')
    def ingest():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError('请提交日志对象')
        records, namespace = data.get('records'), data.get('namespace')
        if not isinstance(records, list) or len(records) > 1000:
            raise ValueError('records 必须是数组，最多 1000 条')
        if not isinstance(namespace, str) or not 1 <= len(namespace.strip()) <= 80:
            raise ValueError('namespace 需为 1–80 个字符')
        namespace = namespace.strip()
        accepted = duplicates = skipped = extracted = 0
        affected = set()
        imported = []
        with lock:
            busy = require_idle()
            if busy:
                return busy
            with db() as conn:
                conn.execute('BEGIN IMMEDIATE')
                users = {r['username']: dict(r) for r in conn.execute('''SELECT tasks.id,tasks.student,tasks.username,
                    allocations.project_id,COALESCE(p.name,'') || ' ' || COALESCE(p.description,'') AS project_text
                    FROM tasks LEFT JOIN allocations ON tasks.id=allocations.task_id
                    LEFT JOIN projects p ON p.id=allocations.project_id''')}
                for row_number, record in enumerate(records, 1):
                    try:
                        item = usage_record(conn, record, users, namespace)
                        new, has_source, enriched = save_usage(conn, item, namespace) if item else (False, False, False)
                    except ValueError as exc:
                        raise ValueError(f'第 {row_number} 条：{exc}') from None
                    if item is None:
                        skipped += 1
                        continue
                    if new or enriched:
                        imported.append(item)
                    if new:
                        accepted += 1
                    else:
                        duplicates += 1
                    if has_source:
                        affected.add(item['task_id'])
                        extracted += 1
                capture_usage_alerts(conn, imported, log, now, uid)
                log(conn, None, None, 'import_usage', f'接收 {accepted} 条调用，重复 {duplicates} 条，{extracted} 条含组员材料。')
            if affected:
                launch(sorted(affected))
        return jsonify(ok=True, accepted=accepted, duplicates=duplicates, skipped=skipped, extracted=extracted), 202 if affected else 200

    @app.get('/api/report/slides')
    @require_roles('mentor')
    def slides():
        with db() as conn:
            conn.execute('BEGIN')
            data = snapshot(conn)
            tasks = []
            for row in conn.execute('SELECT * FROM tasks ORDER BY id'):
                t = dict(row)
                assessment = conn.execute('SELECT result,created_at FROM assessments WHERE task_id=? ORDER BY rowid DESC LIMIT 1', (t['id'],)).fetchone()
                t['assessment'] = json.loads(assessment['result']) if assessment else None
                t['assessed_at'] = assessment['created_at'] if assessment else None
                error = conn.execute('SELECT message FROM assessment_failures WHERE task_id=?', (t['id'],)).fetchone()
                t['assessment_error'] = error['message'] if error else None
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

