import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from compliance_agent.graph_store import load_default_graph


def test_active_approval_has_source_and_roles():
    graph = load_default_graph()
    results = graph.find_approval_path("采购", amount=120000)
    assert [x.clause_id for x in results] == ["CLAUSE-PROC-001"]
    assert results[0].source_name == "采购管理制度（2026版）"


def test_amount_below_threshold_does_not_trigger_threshold_clause():
    graph = load_default_graph()
    assert [e.clause_id for e in graph.find_approval_path("采购", amount=50000)] == ["CLAUSE-PROC-003"]


def test_payment_precondition_is_traceable():
    graph = load_default_graph()
    results = graph.payment_preconditions()
    assert len(results) == 1
    assert "验收确认" in results[0].text
