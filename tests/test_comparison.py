from fastapi.testclient import TestClient
from compliance_agent.api import app


def test_version_comparison_is_grounded_and_missing_is_not_repeal(monkeypatch):
    monkeypatch.setenv('COMPLIANCE_GRAPH_BACKEND','local')
    client=TestClient(app)
    response=client.post('/compare',json={'matter':'采购','before':'2025-12-31','after':'2026-01-01'})
    assert response.status_code==200
    data=response.json()
    assert data['status']=='compared'
    assert data['before_facts'][0]['amount_condition']['value']=='80000'
    assert data['after_facts'][0]['amount_condition']['value']=='100000'
    assert data['before_facts'][0]['evidence']['line_start'] is not None
    missing=client.post('/compare',json={'matter':'未知业务','before':'2025-12-31','after':'2026-01-01'}).json()
    assert missing['status']=='insufficient_evidence'


def test_comparison_validates_time_and_filters_restricted_rules(monkeypatch):
    monkeypatch.setenv('COMPLIANCE_GRAPH_BACKEND','local')
    client=TestClient(app)
    assert client.post('/compare',json={'matter':'采购','before':'2026-01-01','after':'2025-01-01'}).status_code==422
    data=client.post('/compare',json={'matter':'供应商准入','before':'2026-01-01','after':'2026-02-01'}).json()
    assert all(f['clause_id']!='CLAUSE-SUPPLIER-002' for f in data['before_facts']+data['after_facts'])
