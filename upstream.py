"""Administrator upstream discovery and bounded, non-streaming smoke tests."""
import json
import socket
import time
import uuid
from http.client import HTTPException
from concurrent.futures import ThreadPoolExecutor
from urllib import error, parse, request as http

from flask import jsonify, request

PROTOCOLS = {'chat': 'OpenAI Chat Completions', 'responses': 'OpenAI Responses',
             'anthropic': 'Anthropic Messages', 'gemini': 'Gemini generateContent'}
PROMPT = 'Reply with only OK.'


class NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward credentials to a redirect target.


def normalize_url(value):
    if not isinstance(value, str) or len(value) > 2000:
        raise ValueError('请输入有效的上游 URL')
    value = value.strip().rstrip('/')
    try:
        parts = parse.urlsplit(value)
        _ = parts.port
    except ValueError:
        raise ValueError('上游 URL 或端口无效') from None
    if (parts.scheme not in ('https', 'http') or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.query or parts.fragment
            or any(c.isspace() or ord(c) < 32 for c in value)):
        raise ValueError('URL 必须是 http(s) 地址，不能包含账号、密码、查询参数或片段')
    for suffix in ('/chat/completions', '/responses', '/messages', '/models'):
        if value.endswith(suffix):
            value = value[:-len(suffix)]
            break
    return value


def bases(url, family):
    path = parse.urlsplit(url).path.rstrip('/')
    if path.endswith(('/v1', '/v1beta', '/v1alpha')):
        return [url]
    version = '/v1beta' if family == 'gemini' else '/v1'
    return [url + version, url]


def transport(url, key, family, payload=None, timeout=12):
    headers = {'Accept': 'application/json', 'Content-Type': 'application/json'}
    if family == 'anthropic':
        headers.update({'x-api-key': key, 'anthropic-version': '2023-06-01'})
    elif family == 'gemini':
        headers['x-goog-api-key'] = key
    else:
        headers['Authorization'] = 'Bearer ' + key
    start = time.monotonic()
    result = {'ok': False, 'http_status': None}
    try:
        req = http.Request(url, headers=headers, data=None if payload is None else json.dumps(payload).encode())
        with http.build_opener(NoRedirect()).open(req, timeout=timeout) as response:
            result['http_status'] = response.status
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            result['error'] = '上游响应超过 2 MB 限制'
        else:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get('error') is not None:
                result['error'] = '上游未返回有效的成功 JSON 对象'
            else:
                result.update(ok=True, data=data)
    except error.HTTPError as exc:
        result['http_status'] = exc.code
        result['error'] = {401: '密钥无效或已过期', 403: '没有访问权限', 404: '接口或模型不存在',
                           405: '接口不支持此请求方式', 429: '额度不足或触发限流',
                           400: '请求参数或模型不兼容', 422: '请求参数或模型不兼容'}.get(exc.code, '上游 HTTP 请求失败')
        exc.close()
    except (TimeoutError, socket.timeout):
        result['error'] = '连接或响应超时，请稍后重试'
    except error.URLError:
        result['error'] = '连接失败，请检查地址、网络与 TLS 证书'
    except (ValueError, UnicodeError):
        result['error'] = '上游响应不是有效 JSON'
    except (OSError, HTTPException):
        result['error'] = '上游连接中断'
    result['latency_ms'] = round((time.monotonic() - start) * 1000)
    return result


def discover_family(config, family):
    attempts = []
    for base in bases(config['base_url'], family):
        result = transport(base + '/models', config['api_key'], family)
        data = result.pop('data', {})
        rows = data.get('models' if family == 'gemini' else 'data')
        if result['ok']:
            if not isinstance(rows, list):
                result.update(ok=False, error='响应不符合模型列表格式')
            else:
                models = []
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    mid = row.get('name' if family == 'gemini' else 'id')
                    if isinstance(mid, str) and 0 < len(mid) <= 300:
                        models.append(mid)
                result.update(models=sorted(set(models)), truncated=bool(data.get('has_more') or data.get('nextPageToken')))
        result.update(family=family, base_url=base)
        attempts.append(result)
        if result['ok'] or result['http_status'] in (401, 403, 429) or result['http_status'] is None:
            break
    return attempts


def smoke_payload(protocol, model):
    if protocol == 'chat':
        return '/chat/completions', {'model': model, 'messages': [{'role': 'user', 'content': PROMPT}], 'max_tokens': 64, 'stream': False}
    if protocol == 'responses':
        return '/responses', {'model': model, 'input': PROMPT, 'max_output_tokens': 128, 'stream': False}
    if protocol == 'anthropic':
        return '/messages', {'model': model, 'messages': [{'role': 'user', 'content': PROMPT}], 'max_tokens': 64, 'stream': False}
    model = model.removeprefix('models/')
    return '/models/' + parse.quote(model, safe='') + ':generateContent', {
        'contents': [{'parts': [{'text': PROMPT}]}], 'generationConfig': {'maxOutputTokens': 128}}


def output_text(protocol, data):
    if protocol == 'chat':
        return data.get('choices', [{}])[0].get('message', {}).get('content', '')
    if protocol == 'responses':
        return ''.join(p.get('text', '') for item in data.get('output', [])
                       if item.get('type') == 'message' for p in item.get('content', []) if p.get('type') == 'output_text')
    if protocol == 'anthropic':
        return ''.join(p.get('text', '') for p in data.get('content', []) if p.get('type') == 'text')
    return ''.join(p.get('text', '') for p in data.get('candidates', [{}])[0].get('content', {}).get('parts', [])
                   if not p.get('thought'))


def smoke(config, model, protocol):
    discovery = config.get('discovery') or {}
    found = [a for a in discovery.get('attempts', []) if a['ok']]
    protocols = list(PROTOCOLS) if protocol == 'auto' else [protocol]
    if protocol == 'auto':
        protocols.sort(key=lambda p: not any(a['family'] == ('openai' if p in ('chat', 'responses') else p) for a in found))
    attempts = []
    for proto in protocols:
        family = 'openai' if proto in ('chat', 'responses') else proto
        choices = [a['base_url'] for a in found if a['family'] == family] or bases(config['base_url'], family)
        for base in choices:
            endpoint, payload = smoke_payload(proto, model)
            result = transport(base + endpoint, config['api_key'], family, payload)
            data = result.pop('data', {})
            if result['ok']:
                try:
                    text = output_text(proto, data)
                    if not isinstance(text, str) or not text.strip():
                        raise ValueError()
                    usage = data.get('usage', data.get('usageMetadata', {}))
                    fields = ('prompt_tokens', 'completion_tokens', 'total_tokens', 'input_tokens', 'output_tokens',
                              'promptTokenCount', 'candidatesTokenCount', 'totalTokenCount')
                    usage = {k: v for k, v in usage.items() if k in fields and type(v) is int and v >= 0} if isinstance(usage, dict) else {}
                    result.update(output=text.replace(config['api_key'], '[REDACTED]')[:1000], usage=usage)
                except (TypeError, KeyError, IndexError, AttributeError, ValueError):
                    result.update(ok=False, error='响应未包含可用文本；可能是模型类型不匹配或输出额度不足')
            result.update(protocol=proto, base_url=base)
            attempts.append(result)
            if result['ok']:
                return {'ok': True, 'model': model, 'attempts': attempts, 'result': result}
            # Only fall through to another endpoint on an absent/incompatible route.
            if result['http_status'] not in (400, 404, 405, 422):
                return {'ok': False, 'model': model, 'attempts': attempts}
    return {'ok': False, 'model': model, 'attempts': attempts}


def install_upstream(app, db, now):
    with db() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS upstream_config (
            id INTEGER PRIMARY KEY CHECK(id=1), base_url TEXT NOT NULL, api_key TEXT NOT NULL,
            revision TEXT NOT NULL, discovery TEXT, smoke TEXT, updated_at TEXT NOT NULL)''')

    def config():
        with db() as conn:
            row = conn.execute('SELECT * FROM upstream_config WHERE id=1').fetchone()
        if not row:
            return None
        value = dict(row)
        for field in ('discovery', 'smoke'):
            value[field] = json.loads(value[field]) if value[field] else None
        return value

    def public(value):
        if value is None:
            return {'configured': False}
        result = {k: v for k, v in value.items() if k not in ('api_key', 'id')}
        result.update(configured=True, has_key=True)
        # Defend against an upstream echoing the credential in models or generated text.
        def redact(item, field=None):
            if isinstance(item, str):
                return item.replace(value['api_key'], '[REDACTED]') if field in ('model', 'models', 'output') else item
            if isinstance(item, list):
                return [redact(v, field) for v in item]
            if isinstance(item, dict):
                return {k: redact(v, k) for k, v in item.items()}
            return item
        # Preserve protocol identifiers and revision tokens even with short local API keys.
        return redact(result)

    def body():
        value = request.get_json(silent=True)
        if not isinstance(value, dict):
            raise ValueError('请提交 JSON 对象')
        return value

    def current(data):
        value = config()
        if not value:
            raise ValueError('请先保存上游配置')
        if data.get('revision') != value['revision']:
            raise ValueError('上游配置已变化，请刷新页面后重试')
        return value

    def save_result(value, field, result):
        result['checked_at'] = now()
        # Results are sanitized before persistence as well as before delivery.
        value[field] = result
        result = public(value)[field]
        with db() as conn:
            cursor = conn.execute(f'UPDATE upstream_config SET {field}=? WHERE id=1 AND revision=?',
                                  (json.dumps(result, ensure_ascii=False), value['revision']))
            if not cursor.rowcount:
                return jsonify(error='测试期间配置已修改，结果已丢弃，请重新测试'), 409
        value[field] = result
        return jsonify(public(value))

    @app.get('/api/upstream')
    def get_upstream():
        return jsonify(public(config()))

    @app.post('/api/upstream')
    def save_upstream():
        data = body()
        url = normalize_url(data.get('base_url'))
        key = data.get('api_key', '')
        if not isinstance(key, str) or len(key) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in key):
            raise ValueError('API Key 需为不含空白的 ASCII 字符')
        with db() as conn:
            old = conn.execute('SELECT * FROM upstream_config WHERE id=1').fetchone()
            if old and data.get('revision') != old['revision']:
                return jsonify(error='配置已在其他页面修改，请刷新后重试'), 409
            if not key:
                if not old or old['base_url'] != url:
                    raise ValueError('首次接入或更换 URL 时，请填写 API Key')
                key = old['api_key']
            cursor = conn.execute('''INSERT INTO upstream_config VALUES (1,?,?,?,NULL,NULL,?)
                ON CONFLICT(id) DO UPDATE SET base_url=excluded.base_url,api_key=excluded.api_key,
                revision=excluded.revision,discovery=NULL,smoke=NULL,updated_at=excluded.updated_at
                WHERE upstream_config.revision=?''',
                         (url, key, uuid.uuid4().hex, now(), old['revision'] if old else None))
            if not cursor.rowcount:
                return jsonify(error='配置已在其他页面修改，请刷新后重试'), 409
        return jsonify(public(config()))

    @app.post('/api/upstream/discover')
    def discover():
        value = current(body())
        with ThreadPoolExecutor(max_workers=3) as pool:
            groups = list(pool.map(lambda family: discover_family(value, family), ('openai', 'anthropic', 'gemini')))
        attempts = [item for group in groups for item in group]
        return save_result(value, 'discovery', {'ok': any(a['ok'] for a in attempts), 'attempts': attempts})

    @app.post('/api/upstream/smoke')
    def test_upstream():
        data = body()
        value = current(data)
        model = data.get('model', '')
        protocol = data.get('protocol', 'auto')
        if not isinstance(model, str) or not 1 <= len(model.strip()) <= 300 or any(ord(c) < 32 for c in model):
            raise ValueError('请输入模型 ID（1–300 个字符）')
        if protocol not in ('auto', *PROTOCOLS):
            raise ValueError('不支持的通信方式')
        return save_result(value, 'smoke', smoke(value, model.strip(), protocol))
