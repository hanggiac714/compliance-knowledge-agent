"""Real HTTP faults + shared PostgreSQL circuit + configured primary smoke."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.model_client import chat_json,ModelTransportError,ModelOutputError,ModelRequestError
from compliance_agent.model_policy import ModelProfile
from compliance_agent.model_circuit import CircuitStore,CircuitOpen
from compliance_agent.execution import Execution,Limits,current_execution,ExecutionStopped
from compliance_agent.settings import ROOT


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--probe');args=parser.parse_args()
    if args.probe:
        try:CircuitStore().admit(args.probe,1)
        except CircuitOpen:raise SystemExit(2)
        return
    original={name:os.environ.get(name) for name in ['COMPLIANCE_LLM_BASE_URL','COMPLIANCE_LLM_MODEL','COMPLIANCE_LLM_API_KEY','COMPLIANCE_LLM_TIMEOUT_SECONDS','COMPLIANCE_LLM_RETRY_BASE_SECONDS']}
    state=dict(status=200,calls=0,delay=0,invalid=False,statuses=[])
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            import time
            self.rfile.read(int(self.headers['Content-Length']));state['calls']+=1
            if state['delay']:time.sleep(state['delay'])
            status=state['statuses'].pop(0) if state['statuses'] else state['status']
            self.send_response(status);self.end_headers()
            raw=b'fixture-private-body' if state['invalid'] or status!=200 else json.dumps({'choices':[{'finish_reason':'stop','message':{'content':'{"ok":true}'}}],'usage':{'prompt_tokens':3,'completion_tokens':4,'total_tokens':7}}).encode()
            try:self.wfile.write(raw)
            except (BrokenPipeError,ConnectionResetError):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    checks={}
    def run(**limits):
        execution=Execution(Limits(**limits));binding=current_execution.set(execution)
        try:return chat_json('Known synthetic fixture','fixture'),execution,None
        except Exception as error:return None,execution,error
        finally:current_execution.reset(binding)
    try:
        os.environ.update(COMPLIANCE_LLM_BASE_URL='http://127.0.0.1:'+str(server.server_port)+'/v1',COMPLIANCE_LLM_MODEL='known-http-policy-fixture',COMPLIANCE_LLM_API_KEY='fixture-private-key',COMPLIANCE_LLM_RETRY_BASE_SECONDS='0')
        state['statuses']=[429,200];result,execution,error=run()
        checks['429_then_success_bounded']=result=={'ok':True} and execution.counts['model_calls']==2 and execution.counts['retries']==1
        state['status']=503;before=state['calls'];_,execution,error=run()
        checks['5xx_exactly_three_attempts']=isinstance(error,ModelTransportError) and state['calls']-before==3
        before=state['calls'];_,_,error=run();checks['shared_open_circuit_no_network']=isinstance(error,ModelRequestError) and state['calls']==before
        store=CircuitStore();identity=ModelProfile.load().identity
        with store.connect() as conn:conn.execute('UPDATE model_circuits SET open_until=0 WHERE id=?',(identity,))
        def probe(_):
            process=subprocess.run([sys.executable,__file__,'--probe',identity],capture_output=True,timeout=15)
            return process.returncode
        with ThreadPoolExecutor(2) as pool:codes=list(pool.map(probe,range(2)))
        checks['two_processes_single_half_open_probe']=sorted(codes)==[0,2]
        with store.connect() as conn:row=conn.execute('SELECT generation,probe FROM model_circuits WHERE id=?',(identity,)).fetchone()
        store.finish(identity,(row['generation'],row['probe']),True)
        state['status']=200;result,_,error=run();checks['circuit_can_recover']=result=={'ok':True} and store.status(identity)['state']=='closed'
        state['invalid']=True;before=state['calls'];_,_,error=run();checks['invalid_json_not_retried']=isinstance(error,ModelOutputError) and state['calls']==before+1
        state['invalid']=False;state['delay']=.2;os.environ['COMPLIANCE_LLM_TIMEOUT_SECONDS']='.05';before=state['calls']
        _,execution,error=run(model_calls=1,retries=0)
        checks['socket_timeout_classified_and_budgeted']=state['calls']==before+1 and execution.model_attempts[0]['failure']=='timeout'
        # New config identity isolates the budget exercise from the previous circuit.
        os.environ['COMPLIANCE_LLM_MODEL']='known-budget-fixture';os.environ['COMPLIANCE_LLM_TIMEOUT_SECONDS']='1';state['delay']=0;state['status']=503;before=state['calls']
        _,execution,error=run(model_calls=2,retries=1)
        checks['shared_execution_budget_prevents_extra_calls']=isinstance(error,ExecutionStopped) and state['calls']==before+2
        checks['private_body_and_key_absent_from_execution']='fixture-private' not in json.dumps(execution.snapshot())+str(error)
    finally:
        server.shutdown();server.server_close();thread.join(timeout=2)
        for name,value in original.items():
            if value is None:os.environ.pop(name,None)
            else:os.environ[name]=value
    primary=ModelProfile.load();execution=Execution();binding=current_execution.set(execution)
    try:response=chat_json('只输出JSON对象{"material":"申请表"}，不输出其他字段。','已知合成协议验收。')
    finally:current_execution.reset(binding)
    checks['actual_primary_model_smoke']=response.get('material')=='申请表' and bool(execution.model_attempts)
    checks['primary_config_identity_recorded']=all(a['config_id']==primary.identity for a in execution.model_attempts)
    report=dict(passed=all(checks.values()),checks=checks,primary_config_id=primary.identity,primary_config_revision=primary.revision,
        primary_execution=execution.snapshot(),scope='Actual local HTTP fault server, shared PostgreSQL circuit and OS-process admission; configured real primary model smoke only, no second provider or independent quality claim')
    (ROOT/'reports/career-model-policy-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report));assert report['passed']


if __name__=='__main__':main()
