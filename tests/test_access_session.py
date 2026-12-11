import hashlib
import json
import pytest
from fastapi.testclient import TestClient
from compliance_agent.api import app, get_orchestrator


@pytest.fixture(autouse=True)
def identities(monkeypatch,tmp_path):
    registry={hashlib.sha256((role+'-demo').encode()).hexdigest():{'subject':role,'role':role} for role in ['employee','compliance','admin']}
    monkeypatch.setenv('COMPLIANCE_IDENTITIES_JSON',json.dumps(registry))
    monkeypatch.setenv('COMPLIANCE_SESSION_DB',str(tmp_path/'sessions.sqlite3'))


def test_session_clarification_then_answer(monkeypatch):
    monkeypatch.setenv("COMPLIANCE_GRAPH_BACKEND", "local")
    get_orchestrator.cache_clear()
    client = TestClient(app)
    first = client.post('/ask', headers={'X-Compliance-Token':'employee-demo'}, json={'question':'这个业务需要谁审批？','session_id':'s1'})
    assert first.status_code == 200 and first.json()['status'] == 'clarification'
    second = client.post('/ask', headers={'X-Compliance-Token':'employee-demo'}, json={'question':'采购金额超过10万元','session_id':'s1'})
    assert second.status_code == 200 and second.json()['status'] == 'answered'
    assert 'CLAUSE-PROC-001' in [x['clause_id'] for x in second.json()['evidence']]


def test_server_identity_controls_restricted_supplier_clause(monkeypatch):
    monkeypatch.setenv("COMPLIANCE_GRAPH_BACKEND", "local")
    get_orchestrator.cache_clear()
    client = TestClient(app)
    employee = client.post('/ask', headers={'X-Compliance-Token':'employee-demo'}, json={'question':'供应商关联交易风险有哪些？'})
    compliance = client.post('/ask', headers={'X-Compliance-Token':'compliance-demo'}, json={'question':'供应商关联交易风险有哪些？'})
    assert employee.status_code == compliance.status_code == 200
    assert 'CLAUSE-SUPPLIER-002' not in [x['clause_id'] for x in employee.json()['evidence']]
    assert 'CLAUSE-SUPPLIER-002' in [x['clause_id'] for x in compliance.json()['evidence']]


def test_invalid_identity_is_not_treated_as_employee(monkeypatch):
    client = TestClient(app)
    response = client.post('/ask', headers={'X-Compliance-Token':'forged'}, json={'question':'采购需要什么材料？'})
    assert response.status_code == 401


def test_session_is_persisted_and_other_identity_cannot_read_or_append(monkeypatch):
    monkeypatch.setenv('COMPLIANCE_GRAPH_BACKEND','local')
    client=TestClient(app)
    headers={'X-Compliance-Token':'employee-demo'}
    result=client.post('/ask',headers=headers,json={'question':'这个业务需要谁审批？','session_id':'owned'})
    assert result.status_code==200
    history=TestClient(app).get('/sessions/owned',headers=headers)
    assert len(history.json()['turns'])==1
    forbidden={'X-Compliance-Token':'compliance-demo'}
    assert client.get('/sessions/owned',headers=forbidden).status_code==403
    assert client.post('/ask',headers=forbidden,json={'question':'供应商风险','session_id':'owned'}).status_code==403
    assert client.post('/ask',headers=headers,json={'question':'采购','session_id':'owned','as_of':'2025-01-01'}).status_code==409


def test_client_cannot_elevate_role_in_body(monkeypatch):
    monkeypatch.setenv('COMPLIANCE_GRAPH_BACKEND','local')
    client=TestClient(app)
    response=client.post('/ask',json={'question':'供应商关联风险有哪些？','role':'admin'})
    assert response.status_code==200
    assert '关联关系声明' not in response.text
    assert client.post('/ask',json={'question':'谁审批','session_id':'unauthenticated'}).status_code==401
