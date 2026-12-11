"""Fixed test-only model service; never a production inference alternative."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from threading import Lock
import time
state=dict(delay=.2,mode='normal',usage_multiplier=1,active=0,maximum=0,calls=0);lock=Lock()
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        self.send_response(200);self.end_headers();self.wfile.write(json.dumps(state).encode())
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers.get('Content-Length','0'))))
        if self.path=='/control':
            with lock:
                for key in ['delay','mode','usage_multiplier']:
                    if key in body:state[key]=body[key]
                state['maximum']=state['active']
            self.send_response(200);self.end_headers();self.wfile.write(b'{}');return
        with lock:state['active']+=1;state['calls']+=1;state['maximum']=max(state['maximum'],state['active'])
        try:
            time.sleep(state['delay'])
            payload=json.loads(body['messages'][1]['content']);question=payload['question']
            matters=payload['visible_matters'];selected=next((matter for matter in matters if matter in question),matters[0])
            if state['mode']=='hidden':selected='容量事项099'
            plan=dict(decision='execute',tasks=[dict(matter=selected,operation='materials')],reason='none',amount=None)
            multiplier=int(state['usage_multiplier'])
            response=dict(choices=[dict(finish_reason='stop',message=dict(content=json.dumps(plan,ensure_ascii=False)))],usage=dict(prompt_tokens=multiplier,completion_tokens=multiplier,total_tokens=2*multiplier))
            self.send_response(200);self.end_headers()
            try:self.wfile.write(json.dumps(response,ensure_ascii=False).encode())
            except (BrokenPipeError,ConnectionResetError):pass
        finally:
            with lock:state['active']-=1
ThreadingHTTPServer(('0.0.0.0',9000),Handler).serve_forever()
