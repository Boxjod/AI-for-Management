import json
import os
import secrets
from datetime import timedelta
from functools import wraps

from flask import abort, g, jsonify, request, session


def install_access(app, db, dbfile):
    with db() as conn:
        members = [row['username'] for row in conn.execute('SELECT username FROM tasks')]
    path = dbfile.with_suffix('.access.json')
    if not path.exists():
        settings = {
            'session_key': secrets.token_hex(32),
            'ingest_key': secrets.token_urlsafe(32),
            'accounts': {name: secrets.token_urlsafe(24) for name in ['mentor', 'admin', *members]},
        }
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as file:
            json.dump(settings, file, indent=2, ensure_ascii=False)
    settings = json.loads(path.read_text(encoding='utf-8'))
    accounts = settings['accounts']
    verifier_key = os.environ.get('AI4M_QUALITY_VERIFIER_KEY', '')
    if verifier_key and (verifier_key == settings['ingest_key'] or verifier_key in accounts.values()):
        raise ValueError('独立验收程序需要单独的访问密钥')
    roles = {**dict.fromkeys(members, 'student'), 'mentor': 'mentor', 'admin': 'admin'}
    app.secret_key = settings['session_key']
    app.config.update(SESSION_COOKIE_NAME='ai4m_session', SESSION_COOKIE_SAMESITE='Strict',
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=8))

    def actor(username):
        return {'username': username, 'role': roles[username]}

    def matches(value, expected):
        return isinstance(value, str) and isinstance(expected, str) and secrets.compare_digest(
            value.encode('utf-8'), expected.encode('utf-8'))

    def sync_accounts():
        with db() as conn:
            current = {r['username'] for r in conn.execute('SELECT username FROM tasks')}
        updated = False
        for name in current - {'mentor', 'admin'}:
            roles[name] = 'student'
            if name not in accounts:
                accounts[name] = secrets.token_urlsafe(24)
                updated = True
        for name in set(roles) - current - {'mentor', 'admin'}:
            roles.pop(name, None)
            accounts.pop(name, None)
            updated = True
        if updated:
            temporary = path.with_name(path.name + '.tmp')
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as file:
                json.dump(settings, file, indent=2, ensure_ascii=False)
            os.replace(temporary, path)

    sync_accounts()
    app.extensions['sync_access_accounts'] = sync_accounts
    app.extensions['access_settings'] = settings

    @app.before_request
    def authenticate():
        username = session.get('username')
        g.actor = actor(username) if username in roles and username in accounts else None
        portal_actor = app.extensions.get('portal_actor')
        if portal_actor and portal_actor():
            g.actor = {'username': portal_actor(), 'role': 'mentor'}
        if not request.path.startswith('/api/') or request.endpoint in {'login', 'current_session'}:
            return
        if request.endpoint in {'ingest', 'progress'}:
            key = request.headers.get('Authorization', '').removeprefix('Bearer ')
            if key and matches(key, settings['ingest_key']):
                g.actor = {'username': 'collector', 'role': 'collector'}
        if request.endpoint == 'verify_quality_run':
            scheme, _, key = request.headers.get('Authorization', '').partition(' ')
            if verifier_key and scheme == 'Bearer' and matches(key, verifier_key):
                g.actor = {'username': 'quality_verifier', 'role': 'quality_verifier'}
        if g.actor is None:
            abort(401, '请先登录')
        view = app.view_functions.get(request.endpoint)
        if view and view.__module__ in {'pipeline','upstream','project_chat','operations','progress'}:
            allowed = {'mentor', 'collector'} if view.__module__ == 'progress' else {'mentor', 'admin'} if view.__module__ == 'operations' else {'mentor'}
            if g.actor['role'] not in allowed:
                abort(403, '当前账号没有执行此操作的权限')

    @app.get('/api/session')
    def current_session():
        return jsonify(actor=g.actor)

    @app.post('/api/login')
    def login():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError('请填写账号和访问密码')
        username, password = data.get('username'), data.get('password')
        if not isinstance(username, str) or username not in roles or not matches(password, accounts.get(username)):
            abort(401, '账号或访问密码有误')
        session.clear()
        session.permanent = True
        session['username'] = username
        return jsonify(actor=actor(username))

    @app.post('/api/logout')
    def logout():
        session.clear()
        return jsonify(ok=True)


def require_roles(*roles):
    def decorate(view):
        @wraps(view)
        def route(*args, **kwargs):
            if g.actor['role'] not in roles:
                abort(403, '当前账号没有执行此操作的权限')
            return view(*args, **kwargs)
        return route
    return decorate


def require_task(task, *, mentor=True):
    if mentor and g.actor['role'] == 'mentor':
        return
    if g.actor['role'] != 'student' or g.actor['username'] != task['username']:
        abort(403, '只能操作自己的任务')
