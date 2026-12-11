"""Run in Linux image: real local embeddings + real Neo4j + HTTP session."""
import hashlib
import json
import os
import logging
from pathlib import Path
from datetime import date
from fastapi.testclient import TestClient
from compliance_agent import api
from compliance_agent.settings import ROOT,neo4j_driver,neo4j_database
from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph
from compliance_agent.qa_engine import ComplianceQA
from compliance_agent.entity_linker import EntityLinker
from compliance_agent.eval_suite import load_rows,evaluate_suite,sha256_file
from compliance_agent.semantic import resolve_semantically


def main():
    logging.getLogger('neo4j.notifications').setLevel(logging.ERROR)
    os.environ['COMPLIANCE_SEMANTIC_BACKEND']='local'
    cases=[
        ('员工垫付的交通开销如何向公司申请返还','费用报销',['CLAUSE-EXPENSE-001']),
        ('货物验收后向卖方转账需要哪些材料','采购付款',['CLAUSE-PAYMENT-001']),
        ('新合作方进入名单要哪些材料','供应商准入',['CLAUSE-SUPPLIER-001']),
        ('新供货企业成为合格合作对象需要哪些材料','供应商准入',['CLAUSE-SUPPLIER-001']),
    ]
    graph=Neo4jReadOnlyGraph(neo4j_driver(),neo4j_database(),date(2026,6,1),'employee')
    checks={};rows=[]
    try:
        qa=ComplianceQA(graph)
        for index,(question,matter,expected) in enumerate(cases):
            assert not EntityLinker().link(question,'BusinessMatter')
            result=qa.answer(question)
            resolution=result.plan.get('entity_resolution',{})
            actual=[e.clause_id for e in result.evidence]
            checks['real_semantic_match_'+str(index)]=result.status=='answered' and sorted(actual)==sorted(expected) and resolution.get('matter')==matter
            rows.append({'question':question,'expected_matter':matter,'status':result.status,'clauses':actual,'resolution':resolution})
        uncertain=qa.answer('购入一批打印机需要哪些材料')
        checks['low_confidence_clarifies']=uncertain.needs_clarification and not uncertain.evidence
        unrelated=qa.answer('你能讲个笑话吗')
        checks['unrelated_abstains']=unrelated.status=='no_answer' and not unrelated.evidence
        restricted=resolve_semantically('核查合作方的关联风险',graph.active_clauses())
        checks['only_authorized_matters_ranked']=all(c['matter'] in {m for clause in graph.active_clauses() for m in clause.applies_to} for c in restricted['candidates'])
        hidden_only=[c for c in graph.active_clauses() if c.id=='CLAUSE-SUPPLIER-002']
        checks['employee_corpus_excludes_private_clause']=not hidden_only
    finally:graph.close()
    token='semantic-session-acceptance-only'
    os.environ['COMPLIANCE_IDENTITIES_JSON']=json.dumps({hashlib.sha256(token.encode()).hexdigest():{'subject':'semantic-test','role':'employee'}})
    os.environ['COMPLIANCE_SESSION_DB']='/tmp/compliance-semantic-session.sqlite3'
    client=TestClient(api.app);headers={'X-Compliance-Token':token}
    r=client.post('/ask',headers=headers,json={'question':'购入一批打印机需要哪些材料','session_id':'semantic'})
    checks['http_low_confidence']=r.status_code==200 and r.json()['needs_clarification']
    r=client.post('/ask',headers=headers,json={'question':'采购','session_id':'semantic'})
    checks['http_clarification_resumes']=r.status_code==200 and {e['clause_id'] for e in r.json()['evidence']}=={'CLAUSE-PROC-002'}
    from streamlit.testing.v1 import AppTest
    ui=AppTest.from_file(str(ROOT/'app.py'),default_timeout=30).run()
    ui.text_area[0].set_value('员工垫付的交通开销如何向公司申请返还')
    next(b for b in ui.button if b.label=='查询').click().run()
    checks['ui_semantic_answer']=not ui.exception and any('费用报销单' in s.value for s in ui.subheader)
    released={c.id for c in __import__('compliance_agent.graph_store',fromlist=['load_default_graph']).load_default_graph().dataset.clauses}
    class ReleasedGraph(Neo4jReadOnlyGraph):
        def active_clauses(self):return [c for c in super().active_clauses() if c.id in released]
    class FaultGraph:
        def __init__(self,fault):self.fault=fault
        def active_clauses(self):
            if self.fault=='timeout':raise TimeoutError('injected development fault')
            if self.fault=='database_unavailable':raise ConnectionError('injected development fault')
            raise ValueError('injected development fault')
    def factory(row):
        if row.get('fault'):return FaultGraph(row['fault'])
        return ReleasedGraph(neo4j_driver(),neo4j_database(),date.fromisoformat(row['as_of']),row['role'])
    dev=ROOT/'data/eval/midlevel-v1/dev.jsonl'
    report=evaluate_suite(load_rows(dev),factory)
    checks['original_dev_60_with_semantic_enabled']=report['summary']['passed']==60
    output={'passed':all(checks.values()),'checks':checks,'semantic_cases':rows,'original_development':report,
        'development_hash':sha256_file(dev),'runtime':'real quantized BGE ONNX CPU, real Neo4j',
        'limitations':['Thresholds calibrated on small synthetic development questions, not held-out quality.',
                        'Only 4 accepted paraphrases are asserted here; lower-confidence questions clarify.',
                        'A local embedding model does not prove the missing real chat-model extraction/planning.']}
    (ROOT/'reports/semantic-verification.json').write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'passed':output['passed'],'checks':checks},ensure_ascii=True))
    if not output['passed']:raise SystemExit(1)

if __name__=='__main__':main()
