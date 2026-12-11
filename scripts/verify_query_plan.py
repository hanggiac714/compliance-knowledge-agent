"""Verify alias planning, temporal comparison and actual Neo4j multi-hop."""
import json
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph
from compliance_agent.qa_engine import ComplianceQA
from compliance_agent.settings import neo4j_driver,neo4j_database
from compliance_agent.traceability import evidence_paths
from compliance_agent.comparison import CompareRequest,compare_versions
import os


def main():
    driver=neo4j_driver()
    graph=Neo4jReadOnlyGraph(driver,neo4j_database(),role='employee')
    try:
        qa=ComplianceQA(graph)
        cases=[]
        for question in ['采买90000元需要谁审批','供方入库需要哪些资料','采购 报销 谁审批','采购和报销分别准备哪些材料','采购付款缺少合同审核能提交吗']:
            result=qa.answer(question)
            cases.append(dict(question=question,status=result.status,plan=result.plan,
                              clause_ids=[e.clause_id for e in result.evidence]))
        assert cases[0]['clause_ids']==['CLAUSE-PROC-003']
        assert cases[1]['clause_ids']==['CLAUSE-SUPPLIER-001']
        assert cases[2]['status']=='clarification'
        assert {'CLAUSE-PROC-002','CLAUSE-EXPENSE-001'}<=set(cases[3]['clause_ids'])
        assert set(cases[4]['clause_ids'])=={'CLAUSE-PAYMENT-001','CLAUSE-CONTRACT-001'}
        answer=qa.answer('采购付款缺少合同审核能提交吗')
        edges=evidence_paths(graph,answer.evidence)
        assert any(e['relation']=='DEPENDS_ON' and e['target']=='CLAUSE-CONTRACT-001' for e in edges)
        os.environ['COMPLIANCE_GRAPH_BACKEND']='neo4j'
        comparison=compare_versions(CompareRequest(matter='采购',before='2025-12-31',after='2026-01-01'),'employee')
        assert comparison['status']=='compared'
        report={'backend':'real-neo4j','planner':'lexical_not_model','cases':cases,'multihop_edges':edges,'version_comparison':comparison}
        (ROOT/'reports/query-plan-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print('REAL_QUERY_PLAN_OK aliases=2 ambiguity=1 combined=1 multi_hop=1 version_comparison=1')
    finally:driver.close()


if __name__=='__main__':main()
