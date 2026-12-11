from datetime import date
from compliance_agent.entity_linker import EntityLinker
from compliance_agent.graph_store import load_default_graph,ComplianceGraph
from compliance_agent.qa_engine import ComplianceQA,QAResult
from compliance_agent.query_plan import plan_question
from compliance_agent.contracts import Clause,AmountCondition,ApprovalStep
from compliance_agent.langgraph_flow import build_langgraph


def test_aliases_are_canonical_and_typed():
    linker=EntityLinker()
    assert linker.resolve_matter('采购申请需要哪些材料')[0]=='采购'
    assert linker.resolve_matter('供方入库需要哪些资料')[0]=='供应商准入'
    assert {c.value for c in linker.link('部门主管','Role')}=={'部门负责人'}
    assert linker.link('部门主管','BusinessMatter')==[]
    assert linker.resolve_matter('采购付款需要什么')[0]=='采购付款'


def test_multiple_matters_require_explicit_combination_or_clarification():
    linker=EntityLinker()
    assert plan_question('采购 报销 谁审批',linker).decision=='clarify'
    plan=plan_question('采购和报销分别需要哪些材料',linker)
    assert plan.decision=='execute'
    assert {t.matter for t in plan.tasks}=={'采购','费用报销'}


def test_unseen_business_with_different_amount_works_without_qa_code_change():
    graph=load_default_graph()
    template=graph.dataset.clauses[0]
    clause=Clause(id='TEMP-EXPORT',version_id=template.version_id,source_id=template.source_id,
        title='出口审核',text='出口申请超过23000元需由出口负责人审批。',applies_to=['出口申请'],
        approval_roles=['出口负责人'],approval_steps=[ApprovalStep(order=1,role='出口负责人')],
        amount_condition=AmountCondition(operator='gt',value=23000))
    data=graph.dataset.model_copy(deep=True)
    data.clauses.append(clause)
    qa=ComplianceQA(ComplianceGraph(data))
    assert qa.answer('出口申请23000元需要谁审批').status=='no_answer'
    result=qa.answer('出口申请23000.01元需要谁审批')
    assert result.status=='answered'
    assert [e.clause_id for e in result.evidence]==['TEMP-EXPORT']
    assert result.plan['tasks']==[{'matter':'出口申请','operation':'approval'}]


def test_material_alias_queries_and_exceptions_are_grounded():
    qa=ComplianceQA(load_default_graph())
    result=qa.answer('供方入库要准备哪些资料')
    assert result.status=='answered'
    assert '营业执照' in result.answer
    result=qa.answer('标准模板合同能否简化审核')
    assert result.status=='clarification' and not result.evidence
    assert '未修改核心条款' in result.answer
    result=qa.answer('合同简化审核的例外条件是什么')
    assert result.facts and result.limitations
    assert result.plan['provider']=='lexical'


def test_payment_expands_only_explicit_visible_dependencies():
    graph=load_default_graph()
    result=ComplianceQA(graph).answer('采购付款缺少合同审核可以提交吗')
    assert {e.clause_id for e in result.evidence}=={'CLAUSE-PAYMENT-001','CLAUSE-CONTRACT-001'}
    graph.role='employee'
    assert all(c.id!='CLAUSE-SUPPLIER-002' for c in graph.dependency_clauses(['CLAUSE-SUPPLIER-001']))


def test_old_evidence_is_rejected_at_current_date():
    dataset=load_default_graph().dataset
    old=ComplianceGraph(dataset,date(2025,12,31))
    evidence=old.find_approval_path('采购',90000)
    class StaleQA:
        graph=ComplianceGraph(dataset,date(2026,1,1))
        def answer(self,question):
            return QAResult('answered','approval_path','旧版要求',evidence=evidence)
    result=build_langgraph(StaleQA()).invoke({'question':'采购90000元'})
    assert result['human_handoff']
    assert 'evidence_rejected' in result['events']


def test_hidden_clause_is_rejected_even_if_qa_injects_it():
    unrestricted=load_default_graph()
    evidence=[unrestricted.evidence_for_clause(c) for c in unrestricted.active_clauses() if c.id=='CLAUSE-SUPPLIER-002']
    class LeakyQA:
        graph=ComplianceGraph(unrestricted.dataset,role='employee')
        def answer(self,question):
            return QAResult('answered','risk','受限说明',evidence=evidence)
    result=build_langgraph(LeakyQA()).invoke({'question':'关联风险'})
    assert result['evidence']==[]
    assert result['human_handoff']
