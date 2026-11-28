"""Public landing page and session login for the hosted workspace."""
import hmac
import json
import secrets
import threading
import time
from collections import OrderedDict
from datetime import timedelta
from pathlib import Path

from flask import jsonify, redirect, render_template, request, session
from werkzeug.security import check_password_hash


def install_portal(app, config_path):
    config = json.loads(Path(config_path).read_text(encoding='utf-8'))
    for key in ('username', 'password_hash', 'session_secret'):
        if not config.get(key):
            raise ValueError('Missing portal setting: ' + key)
    app.config.update(SECRET_KEY=config['session_secret'], SESSION_COOKIE_NAME='ai4m_session',
                      SESSION_COOKIE_SECURE=config.get('secure_cookie', True),
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=8))
    attempts = OrderedDict()
    attempt_lock = threading.Lock()

    def logged_in():
        return session.get('user') == config['username']

    app.extensions['portal_actor'] = lambda: config['username'] if logged_in() else None

    def csrf_token():
        if 'csrf' not in session:
            session['csrf'] = secrets.token_urlsafe(32)
        return session['csrf']

    def valid_csrf():
        expected = session.get('csrf', '')
        supplied = request.form.get('csrf_token', '')
        return bool(expected and supplied and hmac.compare_digest(expected.encode(), supplied.encode()))

    def home():
        return render_template('portal-home.html', logged_in=logged_in())

    app.view_functions['index'] = home

    @app.route('/login', methods=['GET', 'POST'])
    def portal_login():
        if logged_in():
            return redirect('/workspace', code=303)
        error, status = '', 200
        if request.method == 'POST':
            if not valid_csrf():
                error, status = '页面已过期，请重新输入账号和密码。', 400
            else:
                address = request.remote_addr or 'unknown'
                now = time.monotonic()
                with attempt_lock:
                    recent = [t for t in attempts.pop(address, []) if now-t < 300]
                    limited = len(recent) >= 8
                    attempts[address] = recent if limited else recent + [now]
                    while len(attempts) > 2048:
                        attempts.popitem(last=False)
                if limited:
                    error, status = '尝试次数较多，请在 5 分钟后重试。', 429
                else:
                    password_ok = check_password_hash(config['password_hash'], request.form.get('password', ''))
                    if password_ok and request.form.get('username', '') == config['username']:
                        with attempt_lock:
                            attempts.pop(address, None)
                        session.clear()
                        session['user'] = config['username']
                        session.permanent = True
                        csrf_token()
                        return redirect('/workspace', code=303)
                    error, status = '账号或密码不正确，请重新输入。', 401
        return render_template('portal-login.html', csrf_token=csrf_token(), error=error), status

    @app.post('/logout')
    def portal_logout():
        if not valid_csrf():
            return jsonify(error='页面已过期，请刷新后重试。'), 400
        session.clear()
        return redirect('/', code=303)

    @app.get('/workspace')
    def portal_workspace():
        html = (Path(app.static_folder) / 'index.html').read_text(encoding='utf-8')
        logout = ('<form action="/logout" method="post" class="portal-signout">'
                  f'<input type="hidden" name="csrf_token" value="{csrf_token()}">'
                  '<button class="button small" type="submit">退出登录</button></form>')
        return html.replace('<span id="today"></span>', '<span id="today"></span>' + logout)

    def protect_workspace():
        public_paths = {'/', '/login', '/style.css', '/portal.css', '/favicon.ico',
                        '/student.html', '/student-self.js', '/student-self.css'}
        if request.path in public_paths or request.path.startswith('/v1/') or request.path in {'/api/login','/api/session'}:
            return None
        if request.path.startswith('/api/') and request.headers.get('Authorization','').startswith('Bearer '):
            return None
        if not logged_in() and not session.get('username'):
            if request.path.startswith('/api/'):
                return jsonify(error='请先登录后再访问工作台。', code='authentication_required'), 401
            return redirect('/login', code=303)
        if request.path == '/index.html':
            return redirect('/workspace', code=303)

    # Authentication must run before simulation and any business route hooks.
    app.before_request_funcs.setdefault(None, []).insert(0, protect_workspace)
