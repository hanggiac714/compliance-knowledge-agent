import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[1]/'src'))
from compliance_agent.eval_suite import score_result, summarize
from compliance_agent.graph_store import load_default_graph
from compliance_agent.qa_engine import QAResult, ComplianceQA


def test_empty_evidence_does_not_pass_answerable_case():
    graph=load_default_graph()
    row={'id':'x','category':'approval','question':'采购谁审批','role':'employee','as_of':'2026-06-01',
        'expected_status':'answered','expected_clause_ids':['CLAUSE-PROC-001'],
        'expected_facts':{'CLAUSE-PROC-001':{'approval_steps':[{'order':1,'role':'部门负责人'}]}}}
    scored=score_result(row,QAResult('answered','approval',''),1,graph)
    assert not scored['passed'] and scored['citation_recall']==0
    assert not all(scored['fact_checks'].values())
    assert summarize([scored])['strict_pass_rate']==0


def test_inclusive_amount_language_preserves_both_boundary_rules():
    graph=load_default_graph()
    result=ComplianceQA(graph).answer('采购金额大于等于10万元谁审批？')
    assert {e.clause_id for e in result.evidence}=={'CLAUSE-PROC-001','CLAUSE-PROC-003'}
    assert ComplianceQA(graph).answer('采购金额小于等于10万元谁审批？').evidence[0].clause_id=='CLAUSE-PROC-003'


def test_forged_quote_is_counted_even_when_clause_id_is_correct():
    from dataclasses import replace
    graph=load_default_graph()
    result=ComplianceQA(graph).answer('采购12万元谁审批？')
    result.evidence=[replace(result.evidence[0],text='无需审批')]
    row={'id':'x','category':'quote','question':'x','role':'employee','as_of':'2026-06-01',
        'expected_status':'answered','expected_clause_ids':['CLAUSE-PROC-001']}
    scored=score_result(row,result,1,graph)
    assert scored['misquoted_clause_ids']==['CLAUSE-PROC-001']
    assert not scored['passed']
