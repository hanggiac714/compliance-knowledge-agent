import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from compliance_agent.api import AskRequest, ask, health


def test_api_contract_returns_evidence():
    assert health()["status"] == "ok"
    response = ask(AskRequest(question="采购付款前需要完成哪些前置条件？"))
    assert response.status == "answered"
    assert response.evidence[0].clause_id == "CLAUSE-PAYMENT-001"
