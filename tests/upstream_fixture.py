"""Local HTTP fixture shared by backend and browser integration checks."""
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = 'test-secret-upstream-key'


@contextmanager
def mock_upstream(protocol='chat', listing=True, responder=None, streaming=False, include_usage=True):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, data):
            raw = json.dumps(data).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self.handle_api()

        def do_POST(self):
            self.handle_api()

        def handle_api(self):
            payload = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0')))) if self.command == 'POST' else None
            calls.append({'path': self.path, 'headers': dict(self.headers), 'payload': payload})
            key = self.headers.get('x-api-key') if protocol == 'anthropic' else self.headers.get('x-goog-api-key') if protocol == 'gemini' else self.headers.get('Authorization', '').removeprefix('Bearer ')
            if key != KEY:
                return self.reply(401, {'error': 'invalid key: ' + KEY})
            prefix = '/v1beta' if protocol == 'gemini' else '/v1'
            if self.path == prefix + '/models' and self.command == 'GET' and listing:
                return self.reply(200, {'models': [{'name': 'models/test-model'}]} if protocol == 'gemini' else {'data': [{'id': 'test-model'}]})
            endpoints = {'chat': '/chat/completions', 'responses': '/responses', 'anthropic': '/messages', 'gemini': '/models/test-model:generateContent'}
            if self.path == prefix + endpoints[protocol] and self.command == 'POST':
                reply = responder(payload) if responder else 'OK'
                data = {
                    'chat': {'choices': [{'message': {'content': reply}}], 'usage': {'prompt_tokens': 8, 'completion_tokens': 1}},
                    'responses': {'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': reply}]}], 'usage': {'input_tokens': 8, 'output_tokens': 1}},
                    'anthropic': {'content': [{'type': 'text', 'text': reply}], 'usage': {'input_tokens': 8, 'output_tokens': 1}},
                    'gemini': {'candidates': [{'content': {'parts': [{'text': reply}]}}], 'usageMetadata': {'totalTokenCount': 9}},
                }[protocol]
                if not include_usage:
                    data.pop('usage',None)
                    data.pop('usageMetadata',None)
                if streaming and payload.get('stream'):
                    events = {
                        'chat':[{'choices':[{'delta':{'content':reply}}]}, {'choices':[],**({'usage':data['usage']} if include_usage else {})}],
                        'responses':[{'type':'response.output_text.delta','delta':reply}, {'type':'response.completed','response':data}],
                        'anthropic':[{'type':'message_start','message':{'usage':{'input_tokens':8,'output_tokens':0}}} if include_usage else {'type':'message_start','message':{}}, {'type':'content_block_delta','delta':{'text':reply}}, {'type':'message_delta',**({'usage':{'output_tokens':1}} if include_usage else {})}],
                    }[protocol]
                    raw = ''.join('data: '+json.dumps(event)+'\n\n' for event in events).encode()+b'data: [DONE]\n\n'
                    self.send_response(200)
                    self.send_header('Content-Type','text/event-stream')
                    self.send_header('Content-Length',str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                return self.reply(200, data)
            return self.reply(404, {'error': 'route not found'})

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield 'http://127.0.0.1:' + str(server.server_port), calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
