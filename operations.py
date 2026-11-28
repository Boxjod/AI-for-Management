"""Durable quota approvals, delivery outbox and human incident handling."""
import hmac
import json
import os
import time
import uuid
from functools import wraps

from flask import g, jsonify, request, session


RUNBOOKS = {
    'platform_down': ('平台中断 / 遗留请求', '值班管理员检查进程、磁盘与数据库；保留日志和数据库备份后恢复服务。按请求号向上游核账，结果不明的请求不得自动重放。恢复后完成模型冒烟测试和学生调用验证。'),
    'upstream_down': ('上游服务故障', '暂停新调用，查看供应商状态页并联系支持；人工确认备用上游的模型、价格和数据策略后切换，冒烟测试通过再恢复。'),
    'upstream_balance': ('上游额度不足', '暂停新调用；管理员检查供应商余额、账单与配额，充值或调整上游后冒烟测试。学生预算审批不会充值上游。'),
    'rate_limit': ('上游限流', '降低并发、错峰使用；核查供应商 RPM / TPM。不要把所有 429 当成余额不足，不自动重放可能已计费的调用。'),
    'latency': ('高延迟', '检查本地网络、代理、上游首包时间和模型负载；通知学生保留请求号，必要时人工暂停。长输出也会增加总耗时。'),
    'timeout': ('网络超时 / 连接失败', '检查 DNS、代理和供应商状态。调用可能已在上游执行，先核账，再由学生决定是否重新提交。'),
    'upstream_auth': ('上游凭据异常', '管理员检查 Key 有效期、权限与模型授权，更新后冒烟测试；不得将上游 Key 发给学生。'),
    'invalid_response': ('响应异常 / 流中断', '保留请求号并核对上游日志；不完整输出交由学生确认，缺失用量待人工对账，不能按零消耗结算。'),
    'accounting': ('用量待核账', '按请求号核对供应商账单和平台调用记录；保存核对依据，避免重复导入。未确认用量保持待核账状态。'),
    'notification': ('飞书通知失败', '在平台审批与应急页处理待办；检查机器人权限、接收群与网络。修复后重试投递，重复卡片不会重复增加预算。'),
    'manual': ('人工登记', '指定负责人，记录影响范围、临时措施、恢复验证与后续整改。'),
}


def classify_upstream(status, payload):
    # Inspect only machine-readable codes; never persist provider bodies or keys.
    err = payload.get('error', {}) if isinstance(payload, dict) else {}
    if not isinstance(err, dict):
        err = {}
    codes = {str(err.get(k, '')).lower() for k in ('code', 'type')}
    if status == 402 or codes & {'insufficient_quota', 'insufficient_balance', 'credit_balance_too_low', 'billing_hard_limit_reached'}:
        return 'upstream_balance'
    if status == 429:
        return 'rate_limit'
    if status in (401, 403):
        return 'upstream_auth'
    return 'upstream_down' if status >= 500 else 'invalid_response'


def install_operations(app, db, now):
    def admin_required(view):
        @wraps(view)
        def wrapped(*args,**kwargs):
            if hasattr(g,'actor') and (not g.actor or g.actor.get('role') not in ('mentor','admin')):
                return jsonify(error='需要老师或平台管理员权限'),403
            return view(*args,**kwargs)
        return wrapped

    def admin_actor():
        actor=getattr(g,'actor',None)
        return 'admin:'+str(actor['username'] if actor else session.get('user','local'))

    with db() as conn:
        conn.executescript('''
        CREATE TABLE IF NOT EXISTS quota_requests (
          id TEXT PRIMARY KEY, task_id TEXT NOT NULL, student TEXT NOT NULL, project_id TEXT,
          project_name TEXT, amount INTEGER NOT NULL, reason TEXT NOT NULL, status TEXT NOT NULL,
          created_at TEXT NOT NULL, decided_at TEXT, actor TEXT, decision_note TEXT,
          client_id TEXT NOT NULL, effect TEXT, UNIQUE(task_id,client_id));
        CREATE TABLE IF NOT EXISTS operations_incidents (
          id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, severity TEXT NOT NULL,
          task_id TEXT, project_id TEXT, request_id TEXT, detail TEXT NOT NULL,
          occurrences INTEGER NOT NULL DEFAULT 1, owner TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS operations_audit (
          id INTEGER PRIMARY KEY AUTOINCREMENT, target_id TEXT NOT NULL, actor TEXT NOT NULL,
          action TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS operations_outbox (
          id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, status TEXT NOT NULL,
          attempts INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL DEFAULT 0,
          lease TEXT, message_id TEXT, last_error TEXT);
        CREATE TABLE IF NOT EXISTS gateway_journal (
          id TEXT PRIMARY KEY, task_id TEXT NOT NULL, project_id TEXT, model TEXT NOT NULL,
          status TEXT NOT NULL, started_at TEXT NOT NULL, heartbeat REAL NOT NULL,
          duration REAL, prompt_tokens INTEGER, completion_tokens INTEGER);
        CREATE TABLE IF NOT EXISTS operations_settings (id INTEGER PRIMARY KEY, paused INTEGER NOT NULL DEFAULT 0);
        INSERT OR IGNORE INTO operations_settings(id) VALUES(1);
        ''')

    def audit(conn, target, actor, action, note=''):
        conn.execute('INSERT INTO operations_audit(target_id,actor,action,note,created_at) VALUES(?,?,?,?,?)',
                     (target, actor, action, note, now()))

    def incident(kind, detail='', task_id=None, project_id=None, request_id=None, actor='system'):
        if kind not in RUNBOOKS:
            kind = 'manual'
        with db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute("SELECT id FROM operations_incidents WHERE kind=? AND task_id IS ? AND project_id IS ? AND status!='resolved' LIMIT 1", (kind, task_id, project_id)).fetchone()
            if row:
                conn.execute('UPDATE operations_incidents SET occurrences=occurrences+1,updated_at=?,request_id=COALESCE(?,request_id) WHERE id=?', (now(), request_id, row['id']))
                return row['id']
            iid = 'incident-' + uuid.uuid4().hex
            conn.execute('''INSERT INTO operations_incidents(id,kind,status,severity,task_id,project_id,request_id,detail,created_at,updated_at)
                            VALUES(?,?,?,?,?,?,?,?,?,?)''', (iid, kind, 'open', 'high' if kind in ('platform_down','upstream_balance','upstream_down','accounting') else 'medium', task_id, project_id, request_id, detail[:2000], now(), now()))
            audit(conn, iid, actor, 'opened', detail[:2000])
        return iid

    def reconcile():
        with db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            stale = conn.execute("SELECT * FROM gateway_journal WHERE status='inflight' AND heartbeat<?", (time.time()-900,)).fetchall()
            pending = []
            for row in stale:
                usage = conn.execute('SELECT accounting_status FROM usage WHERE id=?', (row['id'],)).fetchone()
                status = 'done' if usage and usage['accounting_status']=='reported' else 'needs_reconcile'
                conn.execute('UPDATE gateway_journal SET status=? WHERE id=?', (status,row['id']))
                if status == 'needs_reconcile':
                    pending.append(dict(row))
        for row in pending:
            incident('platform_down', '请求超过 15 分钟无心跳，执行与计费结果待核对。',row['task_id'],row['project_id'],row['id'])

    def begin(call_id, student, project_id, model):
        with db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if conn.execute('SELECT paused FROM operations_settings WHERE id=1').fetchone()[0]:
                return False
            conn.execute('INSERT INTO gateway_journal(id,task_id,project_id,model,status,started_at,heartbeat) VALUES(?,?,?,?,?,?,?)',
                         (call_id, student['task_id'], project_id, model, 'inflight', now(), time.time()))
        return True

    def heartbeat(call_id):
        with db() as conn:
            conn.execute('UPDATE gateway_journal SET heartbeat=? WHERE id=?', (time.time(), call_id))

    def end(call_id, status, duration, prompt=None, completion=None):
        with db() as conn:
            conn.execute('UPDATE gateway_journal SET status=?,duration=?,prompt_tokens=?,completion_tokens=?,heartbeat=? WHERE id=?', (status,duration,prompt,completion,time.time(),call_id))

    def decide(rid, action, actor, note):
        if action not in ('approved','rejected'):
            raise ValueError('审批动作无效')
        with db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT * FROM quota_requests WHERE id=?',(rid,)).fetchone()
            if not row:
                raise ValueError('申请不存在')
            if row['status'] != 'pending':
                if row['status'] != action:
                    raise ValueError('申请已完成其他审批决定，请刷新')
                return dict(row)
            effect = {}
            if action == 'approved':
                if not conn.execute('SELECT 1 FROM tasks WHERE id=?',(row['task_id'],)).fetchone():
                    raise ValueError('学生已移除，只能拒绝此申请')
                amount = row['amount']
                if row['project_id']:
                    allocation = conn.execute('SELECT a.quota,p.budget FROM allocations a JOIN projects p ON p.id=a.project_id WHERE a.task_id=? AND a.project_id=?',(row['task_id'],row['project_id'])).fetchone()
                    if not allocation:
                        raise ValueError('学生已不属于该项目，只能拒绝此申请')
                    budget = allocation['budget']+amount
                    quota = allocation['quota']+amount if allocation['quota'] is not None else None
                    if budget > 10**12 or (quota is not None and quota > 10**12):
                        raise ValueError('审批后额度超过允许范围')
                    conn.execute('UPDATE projects SET budget=?,revision=revision+1 WHERE id=?',(budget,row['project_id']))
                    conn.execute('UPDATE allocations SET quota=? WHERE task_id=? AND project_id=?',(quota,row['task_id'],row['project_id']))
                    effect = {'project_budget':budget,'student_project_quota':quota,'added':amount}
                else:
                    setting = conn.execute('SELECT warning_quota FROM student_settings WHERE task_id=?',(row['task_id'],)).fetchone()
                    quota = setting['warning_quota']+amount if setting and setting['warning_quota'] is not None else None
                    if quota is not None and quota > 10**12:
                        raise ValueError('审批后额度超过允许范围')
                    conn.execute('INSERT INTO student_settings(task_id,warning_quota) VALUES(?,?) ON CONFLICT(task_id) DO UPDATE SET warning_quota=excluded.warning_quota',(row['task_id'],quota))
                    effect = {'warning_quota':quota,'added':amount,'unlimited':quota is None}
            conn.execute('UPDATE quota_requests SET status=?,decided_at=?,actor=?,decision_note=?,effect=? WHERE id=?',(action,now(),actor,note,json.dumps(effect),rid))
            audit(conn,rid,actor,action,note)
            return dict(conn.execute('SELECT * FROM quota_requests WHERE id=?',(rid,)).fetchone())

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data,dict):
            raise ValueError('请提供 JSON 对象')
        return data

    def line(data, key, limit=2000, required=True):
        value = data.get(key,'')
        if not isinstance(value,str) or len(value)>limit or (required and not value.strip()):
            raise ValueError(key+' 格式不正确')
        return value.strip()

    def reviewers():
        return {x.strip() for x in os.environ.get('FEISHU_APPROVER_OPEN_IDS','').split(',') if x.strip()}

    def delivery_ready():
        return bool(not app.config['SIMULATION'] and reviewers() and os.environ.get('FEISHU_APPROVAL_CHAT_ID') and len(os.environ.get('AI4M_APPROVAL_BRIDGE_TOKEN','')) >= 32)

    @app.route('/v1/student/quota-requests',methods=['GET','POST'])
    def student_requests():
        student = app.extensions['student_authenticate']()
        if not student:
            return jsonify(error='学生 API Key 无效或已停用'),401
        sid = student['task_id']
        if request.method == 'GET':
            with db() as conn:
                items = [dict(r) for r in conn.execute('SELECT * FROM quota_requests WHERE task_id=? ORDER BY created_at DESC,rowid DESC LIMIT 100',(sid,))]
                projects = [dict(r) for r in conn.execute('SELECT p.id,p.name,a.quota FROM allocations a JOIN projects p ON p.id=a.project_id WHERE a.task_id=?',(sid,))]
            return jsonify(requests=items,projects=projects,student=student['student'])
        data = body()
        amount = data.get('amount')
        if type(amount) is not int or not 1 <= amount <= 10**12:
            raise ValueError('申请量必须为 1 到 1 万亿之间的整数')
        reason, client_id = line(data,'reason'), line(data,'client_id',100)
        pid = data.get('project_id') or None
        if pid is not None and (not isinstance(pid,str) or len(pid)>100):
            raise ValueError('项目格式不正确')
        with db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            old = conn.execute('SELECT * FROM quota_requests WHERE task_id=? AND client_id=?',(sid,client_id)).fetchone()
            if old:
                if (old['amount'],old['reason'],old['project_id']) != (amount,reason,pid):
                    raise ValueError('重复提交编号与原申请内容不一致')
                return jsonify(request=dict(old))
            if conn.execute("SELECT COUNT(*) FROM quota_requests WHERE task_id=? AND status='pending'",(sid,)).fetchone()[0] >= 20:
                return jsonify(error='待审批申请过多，请先联系老师处理'),429
            project = conn.execute('SELECT p.name FROM projects p JOIN allocations a ON a.project_id=p.id WHERE p.id=? AND a.task_id=?',(pid,sid)).fetchone() if pid else None
            if pid and not project:
                raise ValueError('只能为自己加入的项目申请额度')
            rid = 'quota-'+uuid.uuid4().hex
            conn.execute('''INSERT INTO quota_requests(id,task_id,student,project_id,project_name,amount,reason,status,created_at,client_id)
                VALUES(?,?,?,?,?,?,?,?,?,?)''',(rid,sid,student['student'],pid,project['name'] if project else None,amount,reason,'pending',now(),client_id))
            conn.execute('INSERT INTO operations_outbox(id,request_id,status) VALUES(?,?,?)',(uuid.uuid4().hex,rid,'pending'))
            audit(conn,rid,'student:'+sid,'submitted',reason)
            row = dict(conn.execute('SELECT * FROM quota_requests WHERE id=?',(rid,)).fetchone())
        return jsonify(request=row),201

    @app.get('/api/operations')
    @admin_required
    def overview():
        reconcile()
        with db() as conn:
            requests = [dict(r) for r in conn.execute('''SELECT q.*,o.status AS delivery_status,o.attempts,o.last_error FROM quota_requests q
                LEFT JOIN operations_outbox o ON o.request_id=q.id ORDER BY q.created_at DESC,q.rowid DESC LIMIT 200''')]
            incidents = [dict(r) for r in conn.execute('SELECT * FROM operations_incidents ORDER BY updated_at DESC LIMIT 200')]
            history = [dict(r) for r in conn.execute('SELECT * FROM operations_audit ORDER BY id DESC LIMIT 500')]
            journal = [dict(r) for r in conn.execute("SELECT * FROM gateway_journal WHERE status='needs_reconcile' ORDER BY started_at DESC LIMIT 100")]
            paused = bool(conn.execute('SELECT paused FROM operations_settings WHERE id=1').fetchone()[0])
        return jsonify(requests=requests,incidents=incidents,audit=history,journal=journal,paused=paused,delivery_ready=delivery_ready(),runbooks={k:{'title':v[0],'action':v[1]} for k,v in RUNBOOKS.items()})

    @app.post('/api/operations/requests/<rid>/decide')
    @admin_required
    def manual_decision(rid):
        data = body()
        return jsonify(request=decide(rid,data.get('decision'),admin_actor(),line(data,'note')))

    @app.post('/api/operations/gateway')
    @admin_required
    def gateway_control():
        data = body()
        if type(data.get('paused')) is not bool:
            raise ValueError('paused 必须为布尔值')
        note = line(data,'note')
        with db() as conn:
            conn.execute('UPDATE operations_settings SET paused=? WHERE id=1',(int(data['paused']),))
            audit(conn,'gateway',admin_actor(),'pause' if data['paused'] else 'resume',note)
        return jsonify(ok=True)

    @app.post('/api/operations/incidents')
    @admin_required
    def manual_incident():
        data = body()
        return jsonify(id=incident('manual',line(data,'detail'),actor=admin_actor())),201

    @app.post('/api/operations/incidents/<iid>')
    @admin_required
    def incident_update(iid):
        data = body()
        status = data.get('status')
        if status not in ('open','handling','resolved'):
            raise ValueError('事件状态无效')
        owner, note = line(data,'owner',100), line(data,'note')
        with db() as conn:
            if not conn.execute('SELECT 1 FROM operations_incidents WHERE id=?',(iid,)).fetchone():
                raise ValueError('事件不存在')
            conn.execute('UPDATE operations_incidents SET status=?,owner=?,updated_at=? WHERE id=?',(status,owner,now(),iid))
            audit(conn,iid,admin_actor(),status,note)
        return jsonify(ok=True)

    @app.post('/api/operations/journal/<cid>/reconcile')
    @admin_required
    def journal_reconcile(cid):
        data = body()
        note = line(data,'note')
        with db() as conn:
            if not conn.execute("SELECT 1 FROM gateway_journal WHERE id=? AND status='needs_reconcile'",(cid,)).fetchone():
                raise ValueError('此请求不在待核账列表中')
            conn.execute("UPDATE gateway_journal SET status='reconciled' WHERE id=?",(cid,))
            audit(conn,cid,admin_actor(),'reconciled',note)
        return jsonify(ok=True)

    @app.post('/api/operations/outbox/<rid>/retry')
    @admin_required
    def retry_delivery(rid):
        with db() as conn:
            changed = conn.execute("UPDATE operations_outbox SET status='pending',attempts=0,next_at=0 WHERE request_id=? AND status='failed'",(rid,)).rowcount
            if not changed:
                raise ValueError('只能重试投递失败的申请')
            audit(conn,rid,admin_actor(),'retry_delivery')
        return jsonify(ok=True)

    @app.get('/v1/health')
    def health():
        with db() as conn:
            conn.execute('SELECT 1 FROM operations_settings').fetchone()
        return jsonify(ok=True)

    @app.post('/v1/internal/operations')
    def bridge():
        secret = os.environ.get('AI4M_APPROVAL_BRIDGE_TOKEN','')
        supplied = request.headers.get('Authorization','').removeprefix('Bearer ')
        if len(secret)<32 or not hmac.compare_digest(secret.encode(),supplied.encode()):
            return jsonify(error='无权访问审批服务'),403
        data = body()
        action = data.get('action')
        if action == 'maintenance':
            reconcile()
            return jsonify(ok=True)
        if action == 'decide':
            actor = line(data,'actor',100)
            if actor not in reviewers():
                return jsonify(error='此飞书用户不在审批人名单中'),403
            return jsonify(request=decide(line(data,'request_id',100),data.get('decision'),'feishu:'+actor,'飞书卡片审批'))
        if action == 'claim':
            reconcile()
            if not delivery_ready():
                return jsonify(item=None)
            with db() as conn:
                conn.execute('BEGIN IMMEDIATE')
                row = conn.execute("""SELECT o.*,q.student,q.project_name,q.amount,q.reason,q.created_at FROM operations_outbox o JOIN quota_requests q ON q.id=o.request_id
                    WHERE q.status='pending' AND o.status IN ('pending','sending') AND o.next_at<=? ORDER BY o.rowid LIMIT 1""",(time.time(),)).fetchone()
                if not row:
                    return jsonify(item=None)
                item = dict(row)
                lease = uuid.uuid4().hex
                conn.execute("UPDATE operations_outbox SET status='sending',attempts=attempts+1,next_at=?,lease=? WHERE id=?",(time.time()+60,lease,row['id']))
                item.update(lease=lease,chat_id=os.environ['FEISHU_APPROVAL_CHAT_ID'])
            return jsonify(item=item)
        if action == 'delivery':
            oid, lease = line(data,'id',100), line(data,'lease',100)
            ok = data.get('ok') is True
            with db() as conn:
                conn.execute('BEGIN IMMEDIATE')
                row = conn.execute("SELECT * FROM operations_outbox WHERE id=? AND lease=? AND status='sending'",(oid,lease)).fetchone()
                if not row:
                    return jsonify(ok=True)
                status = 'sent' if ok else 'failed' if row['attempts']>=5 else 'pending'
                conn.execute('UPDATE operations_outbox SET status=?,next_at=?,message_id=?,last_error=? WHERE id=? AND lease=?', (status,time.time()+min(300,2**row['attempts']*5),line(data,'message_id',200,False) if ok else None,None if ok else '飞书投递失败，请检查机器人日志和权限',oid,lease))
            if not ok:
                incident('notification','额度申请卡片投递失败，平台可人工审批。')
            return jsonify(ok=True)
        if action == 'outage':
            iid = incident('platform_down','外部监控发现服务不可用，现已恢复。'+line(data,'detail',1000))
            return jsonify(id=iid)
        raise ValueError('未知操作')

    app.extensions['operations'] = {'incident':incident,'begin':begin,'heartbeat':heartbeat,'end':end,'reconcile':reconcile}
