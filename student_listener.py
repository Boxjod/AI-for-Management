"""Optional network listener exposing student model routes only."""
import json
import threading
from werkzeug.serving import make_server

MODEL_PATHS={'/v1/models','/v1/chat/completions','/v1/responses','/v1/messages',
             '/v1/student/quota-requests','/student.html','/student-self.js','/student-self.css'}


class StudentOnly:
    def __init__(self, application):
        self.application=application

    def __call__(self,environ,start_response):
        if environ.get('PATH_INFO') not in MODEL_PATHS:
            body=json.dumps({'error':{'message':'This listener exposes student model endpoints only.'}}).encode()
            start_response('404 Not Found',[('Content-Type','application/json'),('Content-Length',str(len(body)))])
            return [body]
        return self.application(environ,start_response)


def start_student_listener(app,host,port):
    server=make_server(host,port,StudentOnly(app),threaded=True)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    return server
