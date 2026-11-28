"""Student-side workspace proxy. No third-party packages required."""
import argparse
import base64
import json
import os
import socket
import subprocess
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import error, parse, request


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def make_proxy(platform, student_key, cwd, session_id, device_id, port=0):
    """One proxy per workspace; request ai4m metadata can report a finer-grained cwd."""
    parsed=parse.urlsplit(platform)
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Platform must be an http(s) base URL without credentials or query parameters')
    if not student_key or '\n' in student_key or '\r' in student_key:
        raise ValueError('Set AI4M_STUDENT_KEY to the student API key')
    base_meta={'working_directory':str(cwd),'session_id':session_id,'device_id':device_id}

    class Handler(BaseHTTPRequestHandler):
        protocol_version='HTTP/1.0'

        def log_message(self,*args):
            pass

        def do_GET(self):
            self.forward()

        def do_POST(self):
            self.forward()

        def fail(self,code,message):
            self.send_response(code)
            self.send_header('Content-Type','application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'error':{'message':message}}).encode())

        def forward(self):
            path=parse.urlsplit(self.path).path
            if path not in ('/v1/models','/v1/chat/completions','/v1/responses','/v1/messages'):
                return self.fail(404,'Unsupported model endpoint')
            # Local web pages must not silently spend a student's key.
            if self.headers.get('Origin') or self.headers.get('Sec-Fetch-Site'):
                return self.fail(403,'Browser requests are not supported by the workspace proxy')
            meta=dict(base_meta)
            raw=None
            try:
                if self.command=='POST':
                    length=int(self.headers.get('Content-Length','0'))
                    if length<=0 or length>1_000_000:
                        return self.fail(413,'Request must contain JSON smaller than 1 MB')
                    payload=json.loads(self.rfile.read(length))
                    if not isinstance(payload,dict):
                        raise ValueError()
                    extra=payload.pop('ai4m',{})
                    if not isinstance(extra,dict):
                        raise ValueError()
                    # Clients which know their per-request directory may override the launch directory.
                    for field in base_meta:
                        if field in extra:
                            meta[field]=extra[field]
                    raw=json.dumps(payload).encode()
                packed=base64.b64encode(json.dumps(meta,ensure_ascii=False).encode()).decode('ascii')
                headers={'Authorization':'Bearer '+student_key,'Content-Type':'application/json','X-AI4M-Metadata':packed}
                for field in ('anthropic-version','anthropic-beta'):
                    if self.headers.get(field):
                        headers[field]=self.headers[field]
                req=request.Request(platform.rstrip('/')+path,data=raw,headers=headers,method=self.command)
                remote=request.build_opener(NoRedirect()).open(req,timeout=90)
            except (ValueError,UnicodeError):
                return self.fail(400,'Invalid JSON request or metadata')
            except error.HTTPError as exc:
                self.send_response(exc.code)
                self.send_header('Content-Type','application/json')
                self.end_headers()
                self.wfile.write(exc.read(10000))
                exc.close()
                return
            except OSError:
                return self.fail(502,'Cannot connect to the platform')
            try:
                self.send_response(remote.status)
                self.send_header('Content-Type',remote.headers.get('Content-Type','application/json'))
                self.send_header('Connection','close')
                self.end_headers()
                while True:
                    chunk=remote.read1(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                remote.close()

    return ThreadingHTTPServer(('127.0.0.1',port),Handler)


def main():
    parser=argparse.ArgumentParser(description='Route model calls through a student workspace and record directory/session metadata.')
    parser.add_argument('--platform',required=True,help='Teacher platform base URL, e.g. http://teacher:8765')
    parser.add_argument('--cwd',default=str(Path.cwd()),help='Workspace directory; defaults to the directory where the proxy is started')
    parser.add_argument('--session',default=None)
    parser.add_argument('--device',default=socket.gethostname())
    parser.add_argument('--port',type=int,default=18765)
    parser.add_argument('--run',nargs=argparse.REMAINDER,help='Launch a client with proxy API environment variables')
    args=parser.parse_args()
    cwd=Path(args.cwd).resolve()
    if not cwd.is_dir():
        parser.error('Workspace directory does not exist')
    key=os.environ.get('AI4M_STUDENT_KEY','')
    if not key:
        parser.error('Set AI4M_STUDENT_KEY before starting; do not put the key in command-line arguments')
    session=args.session or uuid.uuid4().hex
    server=make_proxy(args.platform,key,cwd,session,args.device,args.port)
    base=f'http://127.0.0.1:{server.server_port}'
    print(json.dumps({'openai_base_url':base+'/v1','anthropic_base_url':base,'working_directory':str(cwd),
                      'device_id':args.device,'session_id':session},ensure_ascii=False),flush=True)
    if args.run:
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        env={**os.environ,'OPENAI_BASE_URL':base+'/v1','OPENAI_API_KEY':'workspace-proxy',
             'ANTHROPIC_BASE_URL':base,'ANTHROPIC_API_KEY':'workspace-proxy'}
        try:
            return subprocess.call(args.run,cwd=cwd,env=env)
        finally:
            server.shutdown()
            server.server_close()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__=='__main__':
    raise SystemExit(main())
