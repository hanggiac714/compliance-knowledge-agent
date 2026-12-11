"""Opt-in real provider + Neo4j verification. Never publishes extracted facts."""
import json
import os
import sys
from pathlib import Path
from datetime import date, datetime, timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.settings import ROOT, load_project_env, neo4j_driver, neo4j_database
from compliance_agent.model_client import configured
from compliance_agent.model_extraction import extract_with_model
from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph
from compliance_agent.qa_engine import ComplianceQA
from compliance_agent.orchestrator import ComplianceOrchestrator
from compliance_agent.release_gate import snapshot,model_identity


def main():
    load_project_env()
    keys=['COMPLIANCE_LLM_BASE_URL','COMPLIANCE_LLM_API_KEY','COMPLIANCE_LLM_MODEL']
    report={'timestamp':datetime.now(timezone.utc).isoformat(),'real_model_called':False,
            'release_fingerprint':snapshot(ROOT)['fingerprint'],
            'model_identity_fingerprint':model_identity(),
            'configuration_present':{k:bool(os.getenv(k)) for k in keys},'checks':{}}
    exit_code=2
    if not configured():
        report['status']='waiting_for_project_model_configuration'
    else:
        os.environ['COMPLIANCE_PLANNER_MODE']='model'
        driver=None
        try:
            source='采购金额超过100000元时，须经部门负责人、财务负责人、总经理依次审批。'
            report['real_model_called']=True
            extraction=extract_with_model(source)
            report['checks']['grounded_extraction_pending_human_review']=(
                extraction['status']=='pending_review' and bool(extraction['payload'].get('facts')))
            # Only hashes and fact counts enter this report; never approve or import.
            report['extraction']={'source_sha256':extraction['source_sha256'],
                'status':extraction['status'],'fact_count':len(extraction['payload'].get('facts',[]))}
            driver=neo4j_driver()
            graph=Neo4jReadOnlyGraph(driver,neo4j_database(),date(2026,6,1),'employee')
            flow=ComplianceOrchestrator(ComplianceQA(graph))
            cases=[('boundary','采购10万元谁审批？','answered',{'CLAUSE-PROC-003'}),
                   ('dependency','采购付款有哪些前置条件？','answered',{'CLAUSE-PAYMENT-001','CLAUSE-CONTRACT-001'}),
                   ('ambiguous','这个业务需要谁审批？','clarification',set())]
            report['plans']=[]
            for name,question,status,citations in cases:
                state=flow.run(question)
                actual={e.clause_id for e in state.result.evidence}
                passed=state.result.status==status and actual==citations and state.result.plan.get('provider')=='model'
                report['checks'][name]=passed
                report['plans'].append({'case':name,'status':state.result.status,'citations':sorted(actual),
                    'events':state.events,'retries':state.retries,'passed':passed})
            report['status']='passed' if all(report['checks'].values()) else 'failed'
            exit_code=0 if report['status']=='passed' else 1
        except Exception as error:
            # Provider messages and validation inputs may contain sensitive text.
            report['status']='failed';report['error_type']=type(error).__name__;exit_code=1
        finally:
            if driver is not None:driver.close()
    report['limitations']=['Synthetic extraction source; no automatic approval or import.',
        'Smoke integration only; not the final frozen evaluation.']
    destination=ROOT/'reports/model-integration.json'
    destination.parent.mkdir(parents=True,exist_ok=True)
    destination.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))
    raise SystemExit(exit_code)


if __name__=='__main__':main()
