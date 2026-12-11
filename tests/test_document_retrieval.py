from datetime import date
from compliance_agent.contracts import BusinessContext
from compliance_agent.graph_store import load_default_graph
from compliance_agent.document_retrieval import rank_passages,conditioned_passages


def test_plain_source_hit_does_not_override_applicability():
    graph=load_default_graph();graph.role='employee'
    clauses=graph.active_clauses()
    scoped=next(c for c in clauses if c.applicable_departments)
    result=conditioned_passages(scoped.text,clauses,BusinessContext(department='不适用部门',business_role='不适用岗位'),limit=20)
    assert scoped.id not in {p['clause_id'] for p in result['passages']}


def test_retrieval_uses_only_supplied_visible_sources():
    graph=load_default_graph();graph.role='employee'
    visible=graph.active_clauses();identities={c.id for c in visible}
    result=rank_passages('供应商准入关联关系风险',visible)
    assert all(row['clause_id'] in identities for row in result)


def test_missing_context_produces_candidates_metadata_not_business_approval():
    graph=load_default_graph();graph.role='employee'
    result=conditioned_passages('采购需要谁审批',graph.active_clauses(),BusinessContext())
    assert result['scope']=='candidate_retrieval_only_not_a_business_decision'
    assert 'department' in result['missing_context']
