from fastapi.testclient import TestClient
from compliance_agent.api import app


def test_explicit_as_of_is_request_scoped(monkeypatch):
    monkeypatch.setenv("COMPLIANCE_GRAPH_BACKEND", "local")
    client = TestClient(app)
    old = client.post("/ask", json={"question":"采购90000元需要谁审批？", "as_of":"2025-12-31"})
    new = client.post("/ask", json={"question":"采购90000元需要谁审批？", "as_of":"2026-01-01"})
    assert old.status_code == new.status_code == 200
    assert [e["clause_id"] for e in old.json()["evidence"]] == ["CLAUSE-PROC-2025-001"]
    assert [e["clause_id"] for e in new.json()["evidence"]] == ["CLAUSE-PROC-003"]
    assert old.json()["evidence"][0]["line_start"] is not None
    assert old.json()["evidence"][0]["page"] is None
