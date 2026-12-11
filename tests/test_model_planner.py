import pytest
from compliance_agent.model_planner import validate_model_plan
from compliance_agent.model_client import ModelOutputError
from compliance_agent.graph_store import load_default_graph
from compliance_agent.qa_engine import ComplianceQA
from compliance_agent.orchestrator import ComplianceOrchestrator
from compliance_agent.entity_linker import EntityLinker


def payload(matter='采购',operation='approval',amount=None):
    return {'decision':'execute','tasks':[{'matter':matter,'operation':operation}],'amount':amount}


def test_model_cannot_change_business_amount_or_add_cypher():
    valid=payload(amount={'operator':'gt','value':'100000','currency':'CNY'})
    result=validate_model_plan(valid,'采购超过10万元谁审批',{'采购','费用报销'})
    assert result.provider=='model' and result.amount.operator=='gt'
    with pytest.raises(ModelOutputError,match='explicit_business'):
        validate_model_plan(payload('费用报销',amount=valid['amount']),'采购超过10万元谁审批',{'采购','费用报销'})
    for changed in [None,{'operator':'gte','value':'100000','currency':'CNY'},{'operator':'gt','value':'99999','currency':'CNY'}]:
        with pytest.raises(ModelOutputError):validate_model_plan(payload(amount=changed),'采购超过10万元谁审批',{'采购'})
    with pytest.raises(ValueError):validate_model_plan(valid|{'cypher':'MATCH (n) DETACH DELETE n'},'采购超过10万元谁审批',{'采购'})
    with pytest.raises(ModelOutputError):validate_model_plan(payload('受限业务'),'不明业务',{'采购'})


def test_model_cannot_execute_empty_duplicate_or_write_tasks():
    for data in [{'decision':'execute','tasks':[]},payload()|{'tasks':[payload()['tasks'][0]]*2},payload(operation='delete')]:
        with pytest.raises(ValueError):validate_model_plan(data,'采购谁审批',{'采购'})


def test_specific_visible_business_not_shadowed_by_invisible_generic_alias():
    plan=validate_model_plan(payload('设备采购事项01','materials'),'设备采购事项01要准备哪些材料？',{'设备采购事项01'})
    assert plan.decision=='execute' and plan.tasks[0].matter=='设备采购事项01'


def test_dependency_is_selected_by_server_and_clarification_text_is_server_owned():
    plan=validate_model_plan(payload('采购付款','preconditions'),'采购付款有哪些前置条件',{'采购付款'})
    assert plan.expand_dependencies
    plan=validate_model_plan({'decision':'clarify','tasks':[],'reason':'ambiguous_matter'},'谁负责',{'采购','费用报销'})
    assert '费用报销' in plan.clarification and not plan.tasks


def test_valid_model_plan_executes_actual_read_tool_then_verifies_evidence(monkeypatch):
    import compliance_agent.model_planner as planner
    monkeypatch.setenv('COMPLIANCE_PLANNER_MODE','model')
    monkeypatch.setattr(planner,'chat_json',lambda *a,**kw:payload('采购付款','preconditions'))
    graph=load_default_graph();graph.role='employee'
    matters=[]
    original=graph.clauses_for_matter
    def spy(matter):matters.append(matter);return original(matter)
    graph.clauses_for_matter=spy
    state=ComplianceOrchestrator(ComplianceQA(graph)).run('采购付款前置条件')
    assert matters==['采购付款']
    assert {e.clause_id for e in state.result.evidence}=={'CLAUSE-PAYMENT-001','CLAUSE-CONTRACT-001'}
    assert 'model_plan_validated' in state.events and 'read_tool:preconditions' in state.events
    assert 'evidence_verified' in state.events


def test_rejected_plan_hands_off_before_any_business_tool(monkeypatch):
    import compliance_agent.model_planner as planner
    monkeypatch.setenv('COMPLIANCE_PLANNER_MODE','model')
    monkeypatch.setattr(planner,'chat_json',lambda *a,**kw:payload('未知保密业务'))
    graph=load_default_graph()
    def forbidden(*args):raise AssertionError('tool must not execute')
    graph.clauses_for_matter=forbidden
    state=ComplianceOrchestrator(ComplianceQA(graph)).run('采购谁审批')
    assert state.human_handoff and not state.result.evidence
    assert state.retries==0


@pytest.mark.parametrize('question,value,operator',[('采购超过十万元谁审批',100000,'gt'),
    ('采购一万二千元谁审批',12000,'eq'),('采购不超过十万零一元谁审批',100001,'lte')])
def test_chinese_amount_is_normalized_before_model_verification(question,value,operator):
    parsed=EntityLinker.amount(question)
    assert parsed.value==value and parsed.operator==operator


def test_negative_amount_cannot_be_treated_as_positive():
    with pytest.raises(ValueError):EntityLinker.amount('采购-100元谁审批')


def test_model_cannot_guess_one_of_explicit_ambiguous_businesses():
    plan=validate_model_plan(payload('合同签署'),'采购合同到底谁审核？',{'采购','合同签署'})
    assert plan.decision=='clarify' and not plan.tasks
    assert plan.provider=='model' and plan.entity_resolution['method']=='server_ambiguity_guard'


def test_payment_dependency_metadata_is_visible_and_does_not_include_policy_text(monkeypatch):
    import json
    import compliance_agent.model_planner as planner
    graph=load_default_graph();graph.role='employee'
    def provider(system,user,**kwargs):
        supplied=json.loads(user)
        assert supplied['matter_dependencies']['采购付款']==['合同签署']
        assert '采购付款' in supplied['linked_matters']
        assert 'text' not in supplied and 'risks' not in supplied
        return payload('采购付款','preconditions')
    monkeypatch.setattr(planner,'chat_json',provider)
    plan=planner.plan_with_model('付款的合同审核前置条件是什么？',graph.active_clauses())
    assert plan.expand_dependencies and plan.decision=='execute'
