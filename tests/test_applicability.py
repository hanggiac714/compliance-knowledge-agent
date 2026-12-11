import hashlib
import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from compliance_agent.contracts import BusinessContext,Clause
from compliance_agent.graph_store import load_default_graph
from compliance_agent.qa_engine import ComplianceQA
from compliance_agent.provenance import validate_provenance


def test_business_scope_requires_both_fields_and_rejects_mismatch():
    qa=ComplianceQA(load_default_graph())
    assert qa.answer('采购备案要哪些材料').needs_clarification
    assert qa.answer('采购备案要哪些材料',BusinessContext(department='总部采购部')).needs_clarification
    context=BusinessContext(department='总部采购部',business_role='采购经办人')
    result=qa.answer('采购报备要哪些材料',context)
    assert result.status=='answered' and result.evidence[0].clause_id=='CLAUSE-PROC-SCOPE-001'
    assert result.facts[0]['applicable_business_roles']==['采购经办人']
    assert qa.answer('采购备案要哪些材料',context.model_copy(update={'department':'销售部'})).status=='no_answer'


def test_exception_all_conditions_required_and_negative_wins():
    qa=ComplianceQA(load_default_graph())
    assert qa.answer('合同能否简化审核',BusinessContext(conditions={'标准模板':True})).needs_clarification
    positive=qa.answer('合同能否简化审核',BusinessContext(conditions={'标准模板':True,'未修改核心条款':True}))
    assert positive.status=='answered' and positive.exception_evaluations[0]['status']=='conditions_met'
    assert '未执行业务审批' in positive.answer and '法务审核' in positive.answer
    negative=qa.answer('合同能否简化审核',BusinessContext(conditions={'标准模板':True,'未修改核心条款':False}))
    assert negative.status=='answered' and negative.exception_evaluations[0]['status']=='not_applicable'
    assert '不能据此采用' in negative.answer


def test_undefined_small_amount_still_needs_human_even_when_asserted():
    result=ComplianceQA(load_default_graph()).answer('费用报销公共交通的例外是什么',BusinessContext(conditions={'小额公共交通支出':True}))
    assert result.exception_evaluations[0]['status']=='manual_confirmation'
    assert result.exception_evaluations[0]['undefined_fields']==['小额的金额上限']
    assert any('不自动认定例外适用' in x for x in result.limitations)


def test_business_conditions_are_strict_and_never_access_roles():
    with pytest.raises(ValueError):BusinessContext(conditions={'标准模板':'yes'})
    with pytest.raises(ValueError):BusinessContext(role='admin')
    graph=load_default_graph();graph.role='employee'
    result=ComplianceQA(graph).answer('供应商准入有哪些风险',BusinessContext(business_role='admin',department='合规部'))
    assert result.status=='no_answer' and not result.evidence


def test_provenance_rejects_forged_scope_operator_and_order():
    root=Path(__file__).parents[1]
    data=load_default_graph().dataset
    assert not validate_provenance(data,root)
    bad=data.model_copy(deep=True)
    bad.clauses[0].amount_condition.operator='gte'
    assert any('operator' in e for e in validate_provenance(bad,root))
    bad=data.model_copy(deep=True)
    bad.clauses[-1].applicable_departments=['分公司']
    assert any('applicable_departments' in e for e in validate_provenance(bad,root))
    bad=data.model_copy(deep=True)
    bad.clauses[0].approval_steps=list(reversed(bad.clauses[0].approval_steps))
    assert any('order_not_grounded' in e for e in validate_provenance(bad,root))


def test_context_clarification_persists_and_clears_after_answer(monkeypatch,tmp_path):
    from compliance_agent import api
    monkeypatch.setenv('COMPLIANCE_GRAPH_BACKEND','local')
    monkeypatch.setenv('COMPLIANCE_SESSION_DB',str(tmp_path/'sessions.db'))
    monkeypatch.setenv('COMPLIANCE_AUDIT_PATH',str(tmp_path/'audit.jsonl'))
    registry={hashlib.sha256(b'employee-scope').hexdigest():{'subject':'scope-user','role':'employee'}}
    monkeypatch.setenv('COMPLIANCE_IDENTITIES_JSON',json.dumps(registry))
    client=TestClient(api.app); headers={'X-Compliance-Token':'employee-scope'}
    payload={'question':'采购备案需要哪些材料','session_id':'scope','context':{'department':'总部采购部'}}
    assert client.post('/ask',json=payload,headers=headers).json()['needs_clarification']
    result=client.post('/ask',headers=headers,json={'question':'我是采购经办人','session_id':'scope','context':{'business_role':'采购经办人'}})
    assert result.status_code==200 and result.json()['status']=='answered'
    assert result.json()['business_context']['department']=='总部采购部'
    assert client.post('/ask',json={'question':'采购备案需要哪些材料','session_id':'scope'},headers=headers).json()['needs_clarification']


def test_exception_rule_cannot_invent_outcome():
    data=load_default_graph().dataset
    row=next(c for c in data.clauses if c.id=='CLAUSE-CONTRACT-001').model_dump()
    row['exception_rules'][0]['effect']='无需审核'
    with pytest.raises(ValueError):Clause.model_validate(row)
