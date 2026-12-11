"""Real HTTP fixture tests; these do not measure a real model's quality."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import pytest
from compliance_agent.model_client import chat_json, ModelOutputError, ModelRequestError
from compliance_agent.graph_store import load_default_graph
from compliance_agent.qa_engine import ComplianceQA
from compliance_agent.orchestrator import ComplianceOrchestrator


@pytest.fixture
def endpoint(monkeypatch,tmp_path):
    state={'status':200,'content':{'decision':'execute','tasks':[{'matter':'采购付款','operation':'preconditions'}]},'calls':0,'finish':'stop'}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            state['calls']+=1
            import time
            if state.get('delay'):time.sleep(state['delay'])
            status=state['statuses'].pop(0) if state.get('statuses') else state['status']
            self.send_response(status)
            if state['status']==302:self.send_header('Location','/redirect-target')
            self.end_headers()
            raw=state.get('raw')
            if raw is None:raw=json.dumps({'choices':[{'finish_reason':state['finish'],'message':{'content':json.dumps(state['content'])}}]}).encode()
            try:self.wfile.write(raw)
            except (BrokenPipeError,ConnectionResetError):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    monkeypatch.setenv('COMPLIANCE_LLM_BASE_URL',f'http://127.0.0.1:{server.server_port}/v1')
    monkeypatch.setenv('COMPLIANCE_LLM_API_KEY','fixture-secret-never-log')
    monkeypatch.setenv('COMPLIANCE_LLM_MODEL','http-fixture')
    monkeypatch.setenv('COMPLIANCE_PLANNER_MODE','model')
    monkeypatch.setenv('COMPLIANCE_LLM_STATE_DB',str(tmp_path/'model-state.db'))
    monkeypatch.setenv('COMPLIANCE_LLM_RETRY_BASE_SECONDS','0')
    yield state
    server.shutdown();server.server_close();thread.join(timeout=2)


def test_http_plan_executes_evidence_tools(endpoint):
    result=ComplianceOrchestrator(ComplianceQA(load_default_graph())).run('采购付款前置条件')
    assert endpoint['calls']==1 and not result.human_handoff
    assert 'model_plan_validated' in result.events
    assert {e.clause_id for e in result.result.evidence}=={'CLAUSE-PAYMENT-001','CLAUSE-CONTRACT-001'}


@pytest.mark.parametrize('status,calls',[(503,3),(429,3),(401,1)])
def test_http_retry_budget_and_sanitized_errors(endpoint,status,calls):
    endpoint.update(status=status,raw=b'fixture-secret-never-log provider details')
    result=ComplianceOrchestrator(ComplianceQA(load_default_graph())).run('采购谁审批')
    assert endpoint['calls']==calls and result.human_handoff
    assert not result.result.evidence
    assert 'fixture-secret' not in str(result)


@pytest.mark.parametrize('mode',['redirect','large','truncated','invalid_json'])
def test_untrusted_transport_responses_rejected(endpoint,mode):
    if mode=='redirect':endpoint['status']=302
    if mode=='large':endpoint['raw']=b'x'*(2*1024*1024+1)
    if mode=='truncated':endpoint['finish']='length'
    if mode=='invalid_json':endpoint['raw']=b'{broken'
    with pytest.raises((ModelOutputError,ModelRequestError)) as error:chat_json('system','user')
    assert endpoint['calls']==1 and 'fixture-secret' not in str(error.value)


def test_429_recovery_and_shared_request_budget(endpoint):
    from compliance_agent.execution import Execution,current_execution
    endpoint['statuses']=[429,200]
    run=Execution();binding=current_execution.set(run)
    try:chat_json('system','user')
    finally:current_execution.reset(binding)
    assert endpoint['calls']==2 and run.counts['model_calls']==2 and run.counts['retries']==1
    assert [a['http_status'] for a in run.model_attempts]==[429,200]
    assert 'fixture-secret' not in json.dumps(run.snapshot())


def test_timeout_is_classified_and_bounded(endpoint,monkeypatch):
    from compliance_agent.model_client import ModelTransportError
    endpoint['delay']=.2
    monkeypatch.setenv('COMPLIANCE_LLM_TIMEOUT_SECONDS','.05')
    with pytest.raises(ModelTransportError) as error:chat_json('system','user',max_attempts=1)
    assert error.value.kind=='timeout' and endpoint['calls']==1


def test_budget_prevents_nested_transport_calls(endpoint):
    from compliance_agent.execution import Execution,Limits,current_execution,ExecutionStopped
    endpoint['status']=503
    run=Execution(Limits(model_calls=2,retries=1));binding=current_execution.set(run)
    try:
        with pytest.raises(ExecutionStopped):chat_json('system','user')
    finally:current_execution.reset(binding)
    assert endpoint['calls']==2 and run.counts['model_calls']==2


def test_open_circuit_blocks_network_and_half_open_recovers(endpoint):
    from compliance_agent.model_circuit import CircuitStore,CircuitOpen
    from compliance_agent.model_policy import ModelProfile
    from compliance_agent.model_client import ModelTransportError
    from concurrent.futures import ThreadPoolExecutor
    endpoint['status']=503
    with pytest.raises(ModelTransportError):chat_json('system','user')
    with pytest.raises(ModelRequestError,match='circuit_open'):chat_json('system','user')
    assert endpoint['calls']==3
    store=CircuitStore();profile=ModelProfile.load()
    with store.connect() as conn:conn.execute('UPDATE model_circuits SET open_until=0 WHERE id=?',(profile.identity,))
    def admit(_):
        try:return store.admit(profile.identity,profile.timeout)
        except CircuitOpen:return None
    with ThreadPoolExecutor(2) as pool:tickets=list(pool.map(admit,range(2)))
    assert sum(t is not None for t in tickets)==1
    store.finish(profile.identity,next(t for t in tickets if t is not None),True)
    endpoint['status']=200
    chat_json('system','user');assert endpoint['calls']==4 and store.status(profile.identity)['state']=='closed'


def test_late_probe_cannot_close_newer_probe(endpoint):
    from compliance_agent.model_circuit import CircuitStore
    from compliance_agent.model_policy import ModelProfile
    store=CircuitStore();identity=ModelProfile.load().identity
    for _ in range(3):store.finish(identity,store.admit(identity,1),False)
    with store.connect() as conn:conn.execute('UPDATE model_circuits SET open_until=0 WHERE id=?',(identity,))
    old=store.admit(identity,1)
    with store.connect() as conn:conn.execute('UPDATE model_circuits SET probe_until=0 WHERE id=?',(identity,))
    new=store.admit(identity,1)
    store.finish(identity,old,True)
    assert store.status(identity)['state']=='half_open'
    store.finish(identity,new,False)
    assert store.status(identity)['state']=='open'


def test_extraction_task_attempts_do_not_multiply_wire_retries(endpoint,tmp_path):
    from compliance_agent.ingestion import IngestionQueue,draft_document
    from compliance_agent.contracts import PolicyVersion
    from compliance_agent.model_extraction import extract_with_model
    source=tmp_path/'synthetic.md';source.write_text('## 合成条款\n需提交申请表。',encoding='utf-8')
    queue=IngestionQueue(tmp_path/'queue.db',tmp_path)
    job=queue.register(draft_document(tmp_path,source,PolicyVersion(id='V-FIXTURE',policy_id='P-FIXTURE',status='active',effective_from='2026-01-01'),'合成事项'))[0]
    endpoint['status']=503
    for _ in range(3):
        queue.process(extract_with_model,limit=1,job_id=job,auto_retry=True)
        with queue.connect() as conn:conn.execute('UPDATE jobs SET next_attempt_at=0 WHERE id=?',(job,))
    assert endpoint['calls']==3 and queue.get(job)['state']=='failed' and queue.get(job)['attempts']==3
