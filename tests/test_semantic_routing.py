import pytest
from compliance_agent.entity_linker import EntityLinker
from compliance_agent.query_plan import plan_question
from compliance_agent.graph_store import load_default_graph
from compliance_agent.qa_engine import ComplianceQA


def test_semantic_match_is_bounded_by_the_visible_graph(monkeypatch):
    from compliance_agent import semantic
    graph=load_default_graph();graph.role='employee'
    seen=[]
    monkeypatch.setattr(semantic,'semantic_enabled',lambda:True)
    def resolve(question,clauses):
        seen.extend(clauses)
        return {'decision':'matched','matter':'费用报销','candidates':[{'matter':'费用报销','score':.8}]}
    monkeypatch.setattr(semantic,'resolve_semantically',resolve)
    result=ComplianceQA(graph).answer('出差花的钱找公司领回需要哪些材料')
    assert result.status=='answered'
    assert [e.clause_id for e in result.evidence]==['CLAUSE-EXPENSE-001']
    assert 'CLAUSE-SUPPLIER-002' not in {c.id for c in seen}


def test_close_candidates_clarify_without_executing_a_tool():
    resolution={'decision':'clarify','candidates':[{'matter':'采购','score':.7},{'matter':'采购付款','score':.69}]}
    plan=plan_question('钱的事情谁负责',EntityLinker(),resolution)
    assert plan.decision=='clarify' and not plan.tasks
    assert '采购付款' in plan.clarification


def test_encoder_failure_is_explicit_clarification_and_known_alias_still_works(monkeypatch):
    from compliance_agent import semantic
    monkeypatch.setattr(semantic,'semantic_enabled',lambda:True)
    def broken(*args):raise ImportError('private internal path')
    monkeypatch.setattr(semantic,'resolve_semantically',broken)
    qa=ComplianceQA(load_default_graph())
    result=qa.answer('出差花的钱找公司领回')
    assert result.needs_clarification and not result.evidence
    assert result.plan['entity_resolution']['decision']=='unavailable'
    assert 'private' not in result.answer
    assert qa.answer('采购12万元谁审批').status=='answered'


def test_lexical_matter_cannot_be_replaced_by_semantic_suggestion():
    plan=plan_question('采购12万元谁审批',EntityLinker(),{'decision':'matched','matter':'费用报销'})
    assert plan.tasks[0].matter=='采购'
