import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from compliance_agent.audit import append_audit, make_audit_event
from compliance_agent.graph_store import load_default_graph
from compliance_agent.orchestrator import ComplianceOrchestrator
from compliance_agent.qa_engine import ComplianceQA


def test_audit_event_can_be_appended(tmp_path):
    state = ComplianceOrchestrator(ComplianceQA(load_default_graph())).run("海外并购项目需要哪条制度审批？")
    path = tmp_path / "audit.jsonl"
    append_audit(path, make_audit_event(state.question, state))
    text = path.read_text(encoding="utf-8")
    assert '"human_handoff": true' in text
    assert state.question not in text
    assert 'question_sha256' in text


def test_http_audit_and_readiness(monkeypatch,tmp_path):
    import json
    from fastapi.testclient import TestClient
    from compliance_agent import api
    monkeypatch.setattr(api,'build_graph',lambda *a,**kw:load_default_graph())
    path=tmp_path/'events.jsonl'
    monkeypatch.setenv('COMPLIANCE_AUDIT_PATH',str(path))
    client=TestClient(api.app)
    assert client.get('/ready').status_code==200
    question='采购12万元谁审批？'
    assert client.post('/ask',json={'question':question}).status_code==200
    event=json.loads(path.read_text(encoding='utf-8'))
    assert len(event['question_sha256'])==64
    assert question not in path.read_text(encoding='utf-8')
    assert 'token' not in event
    class Broken:
        def active_clauses(self):raise ConnectionError('private service detail')
    monkeypatch.setattr(api,'build_graph',lambda *a,**kw:Broken())
    response=client.get('/ready')
    assert response.status_code==503 and 'private' not in response.text


def test_audit_failure_does_not_return_an_unrecorded_success(monkeypatch):
    import pytest
    from compliance_agent import api
    def denied(*args):raise OSError('audit storage unavailable')
    monkeypatch.setattr(api,'append_audit',denied)
    orchestrator=ComplianceOrchestrator(ComplianceQA(load_default_graph()))
    with pytest.raises(OSError):
        api.answer_request(orchestrator,api.AskRequest(question='采购12万元谁审批？'))
