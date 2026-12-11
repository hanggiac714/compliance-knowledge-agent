import copy
from compliance_agent.extraction_review import review_extraction
from compliance_agent.ingestion import IngestionQueue, draft_document
from compliance_agent.contracts import PolicyVersion, Clause
import pytest


TEXT='合成制度。采购事项仅适用研发部及采购专员；金额超过5000元，先由部门负责人、再由财务负责人审批。应提交申请单。2026-01-01生效。标准模板可简化审核但仍需部门负责人签字。依赖条款CLAUSE-PRE-01。'
PAYLOAD={'facts':[{'kind':'material','value':'申请单','quote':'应提交申请单。'}],
         'fields':dict(approval_steps=[dict(order=1,role='部门负责人',quote='先由部门负责人、再由财务负责人审批'),dict(order=2,role='财务负责人',quote='先由部门负责人、再由财务负责人审批')],
                amount_condition=dict(operator='gt',value='5000',currency='CNY',quote='金额超过5000元'),
                applicable_departments=[dict(value='研发部',quote='仅适用研发部及采购专员')],
                applicable_business_roles=[dict(value='采购专员',quote='仅适用研发部及采购专员')],
                effective_from=dict(value='2026-01-01',quote='2026-01-01生效'),
                exceptions=[dict(value='标准模板可简化审核但仍需部门负责人签字',quote='标准模板可简化审核但仍需部门负责人签字')],
                dependencies=[dict(value='CLAUSE-PRE-01',quote='依赖条款CLAUSE-PRE-01')])}


def queue_with_candidate(tmp_path,payload=PAYLOAD,day='2026-01-01'):
    path=tmp_path/'source.md';path.write_text('## 合成采购\n'+TEXT+'\n',encoding='utf-8')
    version=PolicyVersion(id='V1',policy_id='P1',effective_from=day,status='active')
    data=draft_document(tmp_path,path,version,'采购')
    queue=IngestionQueue(tmp_path/'q.sqlite3',tmp_path)
    job=queue.register(data)[0]
    queue.process(lambda text:payload,1)
    return queue,job


def test_structured_candidate_and_explicit_version_proposal(tmp_path):
    queue,job=queue_with_candidate(tmp_path)
    item=queue.get(job);assert item['state']=='pending_review'
    candidate=Clause.model_validate(item['result']['candidate'])
    assert candidate.approval_roles==['部门负责人','财务负责人']
    assert candidate.amount_condition.operator=='gt'
    assert candidate.applicable_departments==['研发部']
    assert candidate.applicable_business_roles==['采购专员']
    assert candidate.dependencies==['CLAUSE-PRE-01']
    assert candidate.exceptions and not candidate.exception_rules
    assert item['result']['proposed_effective_from']=='2026-01-01'
    assert queue.approve(job,candidate,'human-reviewer')['state']=='approved'


@pytest.mark.parametrize('change', ['wrong_amount','wrong_operator','reversed_steps','invented_department','invented_dependency','invented_date'])
def test_grounding_rejects_fields_that_would_change_business_meaning(change):
    payload=copy.deepcopy(PAYLOAD);fields=payload['fields']
    if change=='wrong_amount':fields['amount_condition']['value']='50000'
    if change=='wrong_operator':fields['amount_condition']['operator']='gte'
    if change=='reversed_steps':fields['approval_steps'][0]['role'],fields['approval_steps'][1]['role']='财务负责人','部门负责人'
    if change=='invented_department':fields['applicable_departments'][0]['value']='销售部'
    if change=='invented_dependency':fields['dependencies'][0]['value']='CLAUSE-NONEXISTENT'
    if change=='invented_date':fields['effective_from']['value']='2027-01-01'
    assert review_extraction(TEXT,payload)['status']=='rejected'


def test_date_disagreement_requires_new_intake(tmp_path):
    queue,job=queue_with_candidate(tmp_path,day='2026-02-01')
    candidate=Clause.model_validate(queue.get(job)['result']['candidate'])
    with pytest.raises(ValueError,match='effective_date_mismatch'):queue.approve(job,candidate,'reviewer')


def test_corrections_require_reason_and_keep_before_after(tmp_path):
    queue,job=queue_with_candidate(tmp_path)
    candidate=Clause.model_validate(queue.get(job)['result']['candidate'])
    corrected=candidate.model_copy(update={'risks':['仍需部门负责人签字']})
    with pytest.raises(ValueError,match='correction_reason'):queue.approve(job,corrected,'reviewer')
    queue.approve(job,corrected,'reviewer',reason='核对原文补充仍保留签字要求')
    record=queue.history(job)['review_changes'][0]
    assert record['actor']=='reviewer' and record['reason']
    assert record['before_json']!=record['after_json']
