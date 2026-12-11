"""Actual SQLite import -> fresh isolated PG database -> schema4, twice."""
from datetime import date
import json
import os
from pathlib import Path
import sys
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import psycopg
from psycopg import sql
from compliance_agent.relational import pg_parameters,connect
from compliance_agent.settings import ROOT
from compliance_agent.ingestion import IngestionQueue,draft_document
from compliance_agent.contracts import PolicyVersion,Clause,PolicyDataset
from compliance_agent.sessions import SessionStore
from compliance_agent.access import Principal
from compliance_agent.governance_store import GovernanceStore,DecisionRequest
from compliance_agent.publication_review import ReviewPackageStore,build_review_package
from compliance_agent.publication_workflow import PublicationWorkflow,ConfirmationRequest
from compliance_agent.graph_store import ComplianceGraph
from compliance_agent.state_migration import import_sqlite,current_manifest
from compliance_agent.schema_migrations import apply


def main():
    os.environ['COMPLIANCE_OBSERVABILITY']='off'
    folder=ROOT/'data/runtime/ci-migrations'/uuid.uuid4().hex;folder.mkdir(parents=True)
    paths={name:folder/(name+'.sqlite3') for name in ['sessions','ingestion','governance']}
    SessionStore(paths['sessions']).save('migration-session',Principal('fixture-owner','employee'),'2026-11-21',0,None,'known fixture','answered','fixture answer')
    source=folder/'known.md';source.write_text('## 合成迁移\n迁移事项必须提交申请表。',encoding='utf-8')
    queue=IngestionQueue(paths['ingestion'],folder)
    job=queue.register(draft_document(folder,source,PolicyVersion(id='CI-V',policy_id='CI-P',effective_from='2026-01-01',status='active'),'迁移事项'))[0]
    queue.process(lambda text:{'facts':[dict(kind='material',value='申请表',quote='申请表')]},limit=1,job_id=job)
    queue.approve(job,Clause.model_validate(queue.get(job)['result']['candidate']),'content-reviewer')
    governance=GovernanceStore(paths['governance'])
    governance.register([dict(id='fixture-case',clause_fingerprints={},as_of='2026-11-21',sides=[],kind='fixture')])
    governance.decide('fixture-case',DecisionRequest(expected_revision=0,decision='compatible',reason='明确的迁移协议fixture'),'fixture-reviewer',{})
    package=build_review_package(queue.get(job),ComplianceGraph(PolicyDataset(documents=[],versions=[],clauses=[]),date(2026,11,21),'admin'),folder,date(2026,11,21),'admin-one')
    ReviewPackageStore(paths['governance']).put(package)
    flow=PublicationWorkflow(paths['governance']);flow.create(package,'admin-one')
    flow.confirm(package,'admin-one',ConfirmationRequest(expected_revision=0,reason='已核对合成迁移审批包'))
    name='career_ci_'+uuid.uuid4().hex[:16]
    with psycopg.connect(**pg_parameters(),autocommit=True) as conn:conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    original=os.environ.get('COMPLIANCE_PG_DATABASE');os.environ['COMPLIANCE_PG_DATABASE']=name
    try:
        imported=import_sqlite(paths,folder/'snapshot-one')
        with connect(None,'postgres') as conn:before=current_manifest(conn)
        first=apply();second=apply()
        with connect(None,'postgres') as conn:after=current_manifest(conn)
        repeated=import_sqlite(paths,folder/'snapshot-two')
        report=dict(passed=imported['verified'] and before==after and first['after']==4 and not second['changed'] and repeated['status']=='already_imported',
            database=name,imported_tables=imported['tables'],source_digest=imported['source_digest'],first_upgrade=first,second_upgrade=second,
            business_rows_unchanged=before==after,repeat_import=repeated['status'],scope='Actual local fresh PG database with generated SQLite fixtures and review events; original main files untouched')
        (ROOT/'reports/career-ci-migration.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report));assert report['passed']
    finally:
        if original is None:os.environ.pop('COMPLIANCE_PG_DATABASE',None)
        else:os.environ['COMPLIANCE_PG_DATABASE']=original


if __name__=='__main__':main()
