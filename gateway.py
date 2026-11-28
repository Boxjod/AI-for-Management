"""Authenticated student gateway with per-request directory and session accounting."""
import base64
import hashlib
import json
import time
import uuid
from http.client import HTTPException
from urllib import error, request as http

from flask import Response, jsonify, request, stream_with_context

from pipeline import attribute, metadata
from upstream import NoRedirect, bases, output_text
from operations import classify_upstream


class UsageCapture:
    def __init__(self, protocol):
        self.protocol = protocol
        self.prompt = None
        self.completion = None
        self.text = ''

    def feed(self, data, streaming=False):
        if not isinstance(data, dict):
            return
        target = data.get('response', data.get('message', data))
        if not isinstance(target, dict):
            target = data
        usage = target.get('usage', data.get('usage'))
        if isinstance(usage, dict):
            prompt = usage.get('prompt_tokens', usage.get('input_tokens'))
            completion = usage.get('completion_tokens', usage.get('output_tokens'))
            if type(prompt) is int and prompt >= 0:
                if self.protocol == 'anthropic':
                    prompt += sum(usage.get(k, 0) for k in ('cache_creation_input_tokens', 'cache_read_input_tokens') if type(usage.get(k, 0)) is int and usage.get(k, 0) >= 0)
                self.prompt = max(self.prompt or 0, prompt)
            if type(completion) is int and completion >= 0:
                self.completion = max(self.completion or 0, completion)
        try:
            if not streaming:
                text = output_text(self.protocol, data)
            elif self.protocol == 'chat':
                text = ''.join(c.get('delta', {}).get('content', '') or '' for c in data.get('choices', []))
            elif self.protocol == 'responses':
                text = data.get('delta', '') if data.get('type') == 'response.output_text.delta' else ''
            else:
                text = data.get('delta', {}).get('text', '') if data.get('type') == 'content_block_delta' else ''
            if isinstance(text, str):
                self.text = (self.text + text)[:15000]
        except (TypeError, AttributeError, IndexError, KeyError):
            pass

    @property
    def reported(self):
        return self.prompt is not None and self.completion is not None


def install_gateway(app, db, now):
    def authenticate():
        authorization = request.headers.get('Authorization', '')
        key = authorization[7:] if authorization.startswith('Bearer ') else request.headers.get('x-api-key', '')
        if not key or len(key) > 512:
            return None
        with db() as conn:
            row = conn.execute('''SELECT k.*,t.student,t.username FROM student_keys k JOIN tasks t ON t.id=k.task_id
                LEFT JOIN student_settings s ON s.task_id=t.id
                WHERE k.key_hash=? AND k.revoked_at IS NULL AND COALESCE(s.active,1)=1''', (hashlib.sha256(key.encode()).hexdigest(),)).fetchone()
            if row:
                conn.execute('UPDATE student_keys SET last_used_at=? WHERE id=?', (now(), row['id']))
        return dict(row) if row else None

    app.extensions['student_authenticate'] = authenticate
    ops = app.extensions['operations']

    def configuration(family):
        with db() as conn:
            row = conn.execute('SELECT * FROM upstream_config WHERE id=1').fetchone()
        if not row:
            return None
        config = dict(row)
        discovery = json.loads(config['discovery'] or '{}')
        matches = [a['base_url'] for a in discovery.get('attempts', []) if a.get('ok') and a['family'] == family]
        config['resolved_url'] = matches[0] if matches else bases(config['base_url'], family)[0]
        test = json.loads(config['smoke'] or '{}')
        if test.get('ok') and ('openai' if test['result']['protocol'] in ('chat','responses') else test['result']['protocol']) == family:
            config['resolved_url'] = test['result']['base_url']
        return config

    def record_call(student, model, payload, meta, attribution, capture, key_id, call_id, key):
        input_text = json.dumps(payload.get('messages', payload.get('input', '')), ensure_ascii=False)[:15000].replace(key, '[REDACTED]')
        output = capture.text.replace(key, '[REDACTED]')
        prompt, completion = capture.prompt or 0, capture.completion or 0
        with db() as conn:
            # Student removal or demo reset during a request must not attach to a new identity.
            if not conn.execute('SELECT 1 FROM student_keys WHERE id=? AND task_id=?', (key_id, student['task_id'])).fetchone():
                return
            pid = attribution['project_id']
            if pid and not conn.execute('SELECT 1 FROM projects WHERE id=?', (pid,)).fetchone():
                attribution = dict(project_id=None, category='unassigned', attribution_reason='请求期间项目已移除')
            conn.execute("DELETE FROM usage WHERE task_id=? AND source='虚构演示'", (student['task_id'],))
            conn.execute('''INSERT INTO usage (id,student,model,tokens,created_at,source,project_id,task_id,
                prompt_tokens,completion_tokens,input_text,output_text,request_id,category,working_directory,
                session_id,device_id,api_key_id,attribution_reason,accounting_status)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (call_id,student['student'],model,prompt+completion,now(),'学生网关调用',attribution['project_id'],student['task_id'],
                 capture.prompt,capture.completion,input_text,output,call_id,attribution['category'],meta['working_directory'],
                 meta['session_id'],meta['device_id'],key_id,attribution['attribution_reason'],'reported' if capture.reported else 'missing'))
            if attribution['project_id'] and (input_text or output):
                conn.execute('INSERT INTO evidence (id,task_id,title,content,source,reported_progress,blocker,created_at,fingerprint,request_id) VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (uuid.uuid4().hex,student['task_id'],'网关调用 · '+call_id[:18],f'【调用输入】\n{input_text}\n【模型输出】\n{output}',
                     'Token 日志自动读取 · 学生网关',None,'',now(),call_id,call_id))
        if attribution['project_id']:
            app.extensions['queue_evaluation']([student['task_id']])

    @app.get('/v1/models')
    def student_models():
        if not authenticate():
            return jsonify(error={'message':'学生 API Key 无效或已停用'}),401
        config = configuration('openai')
        if not config:
            return jsonify(error={'message':'管理员尚未配置上游服务'}),503
        discovery = json.loads(config['discovery'] or '{}')
        models = {m for a in discovery.get('attempts',[]) if a.get('ok') for m in a.get('models',[])}
        test = json.loads(config['smoke'] or '{}')
        if test.get('ok'):
            models.add(test['model'])
        return jsonify(object='list',data=[{'id':m,'object':'model','owned_by':'upstream'} for m in sorted(models)])

    @app.post('/v1/chat/completions')
    @app.post('/v1/responses')
    @app.post('/v1/messages')
    def forward():
        student = authenticate()
        if not student:
            return jsonify(error={'message':'学生 API Key 无效或已停用'}),401
        protocol = {'/v1/chat/completions':'chat','/v1/responses':'responses','/v1/messages':'anthropic'}[request.path]
        family = 'anthropic' if protocol == 'anthropic' else 'openai'
        config = configuration(family)
        if not config:
            return jsonify(error={'message':'管理员尚未配置上游服务'}),503
        payload = request.get_json(silent=True)
        if not isinstance(payload,dict) or not isinstance(payload.get('model'),str) or not 1 <= len(payload['model']) <= 300:
            return jsonify(error={'message':'请提供有效的模型与 JSON 请求'}),400
        raw_meta = payload.pop('ai4m', {})
        encoded_meta = request.headers.get('X-AI4M-Metadata')
        if encoded_meta:
            try:
                if len(encoded_meta)>10000:
                    raise ValueError()
                raw_meta = json.loads(base64.b64decode(encoded_meta,validate=True).decode('utf-8'))
            except (ValueError,UnicodeError):
                return jsonify(error={'message':'会话目录元数据格式错误'}),400
        if not isinstance(raw_meta,dict):
            return jsonify(error={'message':'会话目录元数据必须为对象'}),400
        meta = metadata(raw_meta)
        with db() as conn:
            attribution = attribute(conn,student['task_id'],meta)
        stream = payload.get('stream',False)
        if type(stream) is not bool:
            return jsonify(error={'message':'stream 必须为布尔值'}),400
        if stream and protocol=='chat':
            options = payload.get('stream_options') or {}
            if not isinstance(options,dict):
                return jsonify(error={'message':'stream_options 格式错误'}),400
            payload['stream_options']={**options,'include_usage':True}
        headers={'Content-Type':'application/json','Accept':'text/event-stream' if stream else 'application/json'}
        if family=='anthropic':
            headers.update({'x-api-key':config['api_key'],'anthropic-version':request.headers.get('anthropic-version','2023-06-01')})
            if request.headers.get('anthropic-beta'):
                headers['anthropic-beta']=request.headers['anthropic-beta']
        else:
            headers['Authorization']='Bearer '+config['api_key']
        endpoint=request.path.removeprefix('/v1')
        call_id='call-'+uuid.uuid4().hex
        started=time.monotonic()
        if not ops['begin'](call_id,student,attribution['project_id'],payload['model']):
            return jsonify(error={'message':'管理员已暂停模型调用，请查看应急通知或联系老师','code':'gateway_paused'}),503
        def report(kind, detail=''):
            ops['incident'](kind,detail,student['task_id'],attribution['project_id'],call_id)
        remote=None
        try:
            req=http.Request(config['resolved_url']+endpoint,data=json.dumps(payload).encode(),headers=headers)
            remote=http.build_opener(NoRedirect()).open(req,timeout=60)
        except error.HTTPError as exc:
            status=429 if exc.code==429 else 502
            code=exc.code
            try:
                error_data=json.loads(exc.read(65536))
            except (ValueError,OSError,HTTPException):
                error_data={}
            finally:
                exc.close()
            kind=classify_upstream(code,error_data)
            report(kind,f'上游 HTTP {code}；未自动重试。')
            ops['end'](call_id,'needs_reconcile' if code>=500 else 'failed',time.monotonic()-started)
            return jsonify(error={'message':f'上游请求失败（HTTP {code}），已登记故障，请联系管理员','code':kind,'request_id':call_id}),status
        except (OSError,ValueError,HTTPException):
            report('timeout','连接或等待响应失败；上游执行结果待核实，未自动重试。')
            ops['end'](call_id,'needs_reconcile',time.monotonic()-started)
            return jsonify(error={'message':'上游连接失败，执行结果待核实，请联系管理员','request_id':call_id}),502
        capture=UsageCapture(protocol)
        def finish():
            duration=time.monotonic()-started
            try:
                record_call(student,payload['model'],payload,meta,attribution,capture,student['id'],call_id,config['api_key'])
            except Exception:
                app.logger.error('Student gateway accounting failed for call %s',call_id)
                report('accounting','用量写入失败，请按请求号核对；请求日志保留已捕获的 Token。')
                ops['end'](call_id,'needs_reconcile',duration,capture.prompt,capture.completion)
            else:
                ops['end'](call_id,'done' if capture.reported else 'needs_reconcile',duration,capture.prompt,capture.completion)
                if not capture.reported:
                    report('accounting','上游未返回完整用量，账单待核对。')
            if duration >= app.config.get('GATEWAY_SLOW_SECONDS',30):
                report('latency',f'调用总耗时 {duration:.1f} 秒（包括生成与传输），请检查网络及上游负载。')
        content_type=remote.headers.get('Content-Type','')
        if stream and 'text/event-stream' in content_type:
            @stream_with_context
            def events():
                data_lines=[]
                frame_size=0
                last_heartbeat=time.monotonic()
                terminal=False
                try:
                    while True:
                        line=remote.readline(2_000_001)
                        if not line:
                            break
                        frame_size+=len(line)
                        if frame_size>2_000_000:
                            report('invalid_response','流响应超过帧大小限制。')
                            break
                        decoded=line.decode('utf-8').replace(config['api_key'],'[REDACTED]')
                        if decoded.startswith('data:'):
                            data_lines.append(decoded[5:].strip())
                        if not decoded.strip():
                            packed='\n'.join(data_lines)
                            if packed=='[DONE]':
                                terminal=True
                            try:
                                event=json.loads(packed)
                                capture.feed(event,streaming=True)
                                if isinstance(event,dict):
                                    if event.get('type') in ('response.completed','message_stop'):
                                        terminal=True
                                    if event.get('type') in ('error','response.failed','response.incomplete') or 'error' in event:
                                        report('invalid_response','上游流报告错误或未完成。')
                            except (ValueError,TypeError):
                                pass
                            data_lines=[]
                            frame_size=0
                        if time.monotonic()-last_heartbeat>30:
                            ops['heartbeat'](call_id)
                            last_heartbeat=time.monotonic()
                        yield decoded.encode('utf-8')
                except (OSError,UnicodeError,HTTPException):
                    report('invalid_response','流读取中断。')
                finally:
                    remote.close()
                    if not terminal:
                        report('invalid_response','流未收到结束标志，可能为上游中断或客户端断开。')
                    finish()
            return Response(events(),content_type='text/event-stream',headers={'X-AI4M-Request-Id':call_id,'X-Accel-Buffering':'no'})
        try:
            raw=remote.read(8_000_001)
            if len(raw)>8_000_000:
                raise ValueError()
            data=json.loads(raw)
            if not isinstance(data,dict) or 'error' in data:
                raise ValueError()
            capture.feed(data)
            finish()
            def redact(value):
                if isinstance(value,str):
                    return value.replace(config['api_key'],'[REDACTED]')
                if isinstance(value,list):
                    return [redact(v) for v in value]
                if isinstance(value,dict):
                    return {k:redact(v) for k,v in value.items()}
                return value
            sanitized=json.dumps(redact(data),ensure_ascii=False)
            return Response(sanitized,content_type='application/json',headers={'X-AI4M-Request-Id':call_id})
        except (OSError,ValueError,HTTPException):
            report('invalid_response','响应无效或读取中断；已记录已知用量。')
            finish()
            return jsonify(error={'message':'上游响应无效；已记录调用，用量待核对'}),502
        finally:
            remote.close()
