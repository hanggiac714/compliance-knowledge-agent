"""Actual Neo4j, HTTP/session and Streamlit checks for business applicability."""
import hashlib
import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from compliance_agent.eval_suite import load_rows,evaluate_suite,sha256_file
from compliance_agent.graph_store import load_default_graph,ComplianceGraph
from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph
from compliance_agent.settings import neo4j_driver,neo4j_database
from compliance_agent.qa_engine import ComplianceQA
from compliance_agent.contracts import BusinessContext
from compliance_agent.traceability import evidence_paths


def main():
    labels=ROOT/'data/eval/applicability-v1.jsonl'
    rows=load_rows(labels)
    def factory(row,remote=False):
        day=date.fromisoformat(row['as_of'])
        if remote:return Neo4jReadOnlyGraph(neo4j_driver(),neo4j_database(),day,row['role'])
        return ComplianceGraph(load_default_graph().dataset,day,row['role'])
    reports={name:evaluate_suite(rows,lambda row,remote=remote:factory(row,remote))
             for name,remote in [('local',False),('neo4j',True)]}
    checks={'supplemental_local_16':reports['local']['summary']['passed']==16,
            'supplemental_real_neo4j_16':reports['neo4j']['summary']['passed']==16}
    graph=factory(rows[3],True)
    try:
        result=ComplianceQA(graph).answer(rows[3]['question'],BusinessContext.model_validate(rows[3]['context']))
        edges=evidence_paths(graph,result.evidence)
        checks['actual_department_edge']=any(e['relation']=='APPLICABLE_IN' and e['target']=='总部采购部' for e in edges)
        checks['actual_business_role_edge']=any(e['relation']=='APPLICABLE_FOR' and e['target']=='采购经办人' for e in edges)
        result=ComplianceQA(graph).answer('合同例外是什么')
        checks['actual_exception_decision_edge']=any(e['relation']=='HAS_EXCEPTION_DECISION' for e in evidence_paths(graph,result.evidence))
    finally:graph.close()
    old={key:os.environ.get(key) for key in ['COMPLIANCE_GRAPH_BACKEND','COMPLIANCE_SESSION_DB','COMPLIANCE_AUDIT_PATH','COMPLIANCE_IDENTITIES_JSON']}
    with tempfile.TemporaryDirectory() as folder:
        try:
            os.environ.update(COMPLIANCE_GRAPH_BACKEND='neo4j',COMPLIANCE_SESSION_DB=str(Path(folder)/'sessions.db'),COMPLIANCE_AUDIT_PATH=str(Path(folder)/'audit.jsonl'))
            token='scope-verification-only-not-production'
            os.environ['COMPLIANCE_IDENTITIES_JSON']=json.dumps({hashlib.sha256(token.encode()).hexdigest():{'subject':'scope-verifier','role':'employee'}})
            from fastapi.testclient import TestClient
            from compliance_agent.api import app
            client=TestClient(app);headers={'X-Compliance-Token':token}
            response=client.post('/ask',headers=headers,json={'question':'采购备案需要哪些材料','session_id':'scope','context':{'department':'总部采购部'}})
            checks['http_missing_role_clarifies']=response.status_code==200 and response.json()['needs_clarification']
            response=client.post('/ask',headers=headers,json={'question':'补充完成','session_id':'scope','context':{'business_role':'采购经办人'}})
            checks['http_context_resume']=response.status_code==200 and response.json()['status']=='answered' and response.json()['business_context']['department']=='总部采购部'
            response=client.post('/ask',json={'question':'供应商准入有哪些风险','context':{'business_role':'admin','department':'合规部'}})
            checks['scenario_does_not_elevate_identity']=response.status_code==200 and response.json()['status']=='no_answer' and not response.json()['evidence']
            from streamlit.testing.v1 import AppTest
            ui=AppTest.from_file(str(ROOT/'app.py'),default_timeout=30).run()
            ui.text_area[0].set_value('采购备案需要哪些材料')
            ui.text_input(key='business-department').set_value('总部采购部')
            next(b for b in ui.button if b.label=='查询').click().run()
            checks['ui_missing_role_clarifies']=not ui.exception and any('业务岗位' in s.value for s in ui.subheader)
            ui.text_input(key='business-role').set_value('采购经办人')
            next(b for b in ui.button if b.label=='查询').click().run()
            checks['ui_scope_answer']=not ui.exception and any('采购备案单' in s.value for s in ui.subheader)
            ui.text_area[0].set_value('合同能否简化审核')
            ui.selectbox(key='condition-标准模板').select('是')
            ui.selectbox(key='condition-未修改核心条款').select('是')
            next(b for b in ui.button if b.label=='查询').click().run()
            checks['ui_exception_conditions_met']=not ui.exception and any('满足例外' in s.value for s in ui.subheader)
            ui.selectbox(key='condition-未修改核心条款').select('否')
            next(b for b in ui.button if b.label=='查询').click().run()
            checks['ui_exception_negative']=not ui.exception and any('不能据此采用' in s.value for s in ui.subheader)
        finally:
            for key,value in old.items():
                if value is None:os.environ.pop(key,None)
                else:os.environ[key]=value
    report={'passed':all(checks.values()),'checks':checks,'labels_sha256':sha256_file(labels),
            'label_origin':'synthetic developer labels; supplemental dev cases, not frozen holdout',
            'evaluation':reports,'relationship_edges':edges,'ui_method':'Streamlit AppTest against real Neo4j'}
    (ROOT/'reports/applicability-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'passed':report['passed'],'checks':checks},ensure_ascii=True))
    if not report['passed']:raise SystemExit(1)

if __name__=='__main__':main()
