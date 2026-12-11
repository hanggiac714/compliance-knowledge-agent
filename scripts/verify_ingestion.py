"""Real Neo4j publish verification with explicitly labelled fixture extraction.

This proves queue/approval/import wiring, NOT a real model call or a real human review.
"""
import json
import sys
import uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from compliance_agent.contracts import Clause,PolicyVersion
from compliance_agent.ingestion import IngestionQueue,draft_document
from compliance_agent.neo4j_importer import import_dataset
from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph
from compliance_agent.settings import neo4j_driver,neo4j_database


def main():
    raise SystemExit('Historical midlevel verification: use scripts/verify_career_demo.py and scripts/browser_career_intake.py for current governed release. Frozen legacy evidence remains archived.')
    source=ROOT/'data/policies/fixtures/review-demo.md'
    source.parent.mkdir(parents=True,exist_ok=True)
    source.write_bytes(('# 入库验收专用合成制度\n\n'
        '本文件仅用于队列与数据库联调验收，不代表真实企业制度。\n\n'
        '## 试运行审批\n\n'
        '试运行申请应由验收负责人审批，并提交试运行申请表。\n').encode())
    version=PolicyVersion(id='VER-INGESTION-FIXTURE-2026',policy_id='POL-INGESTION-FIXTURE',effective_from='2026-01-01',status='active')
    draft=draft_document(ROOT,source,version,'试运行申请')
    queue=IngestionQueue(ROOT/'data/runtime'/('verification-'+uuid.uuid4().hex+'.sqlite3'),ROOT)
    job=queue.register(draft)[0]
    assert queue.register(draft)==[job]
    def unavailable(text):raise TimeoutError('controlled fixture failure')
    assert queue.process(unavailable,limit=1)[0]['state']=='failed'
    def fixture_extractor(text):
        return {'facts':[{'kind':'role','value':'验收负责人','quote':'验收负责人审批'},
                         {'kind':'material','value':'试运行申请表','quote':'提交试运行申请表'}]}
    queue.process(fixture_extractor,limit=1,retry_failed=True)
    candidate=Clause.model_validate(queue.get(job)['result']['candidate'])
    queue.approve(job,candidate,'scripted-acceptance-not-human')
    driver,database=neo4j_driver(),neo4j_database()
    try:
        receipt=queue.publish(job,lambda dataset:import_dataset(driver,dataset,ROOT,database))
        again=queue.publish(job,lambda dataset: (_ for _ in ()).throw(AssertionError('already published')))
        assert receipt==again
        graph=Neo4jReadOnlyGraph(driver,database)
        evidence=graph.find_by_matter('试运行申请')
        assert [e.clause_id for e in evidence]==[candidate.id]
        assert graph.required_materials('试运行申请')[candidate.id]==['试运行申请表']
        state=queue.get(job)
        report={'extraction_mode':'fixture_not_real_model','review_mode':'scripted_test_not_human',
                'database':'real-neo4j','queue_state':state['state'],'extraction_attempts':state['attempts'],
                'source':evidence[0].source_uri,'line_start':evidence[0].line_start,
                'checks':{'resume_after_timeout':True,'approval_required':True,'publish_is_idempotent':True,
                          'new_source_queryable':True},'receipt':receipt}
        (ROOT/'reports/ingestion-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print('INGESTION_VERIFIED real_neo4j=true extraction=fixture review=scripted state=published')
    finally:driver.close()


if __name__=='__main__':main()
