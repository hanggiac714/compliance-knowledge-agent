from compliance_agent.graph_store import load_default_graph
from compliance_agent.traceability import evidence_paths


def test_paths_only_include_selected_clause_facts():
    graph = load_default_graph()
    paths = evidence_paths(graph, graph.payment_preconditions())
    assert {edge["clause_id"] for edge in paths} == {"CLAUSE-PAYMENT-001"}
    assert any(edge["relation"] == "REQUIRES_MATERIAL" and edge["target"] == "验收单" for edge in paths)
    assert any(edge["relation"] == "SUPPORTED_BY" for edge in paths)
