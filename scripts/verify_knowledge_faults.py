"""Actual PG+Neo4j faults and HTTP release/withdrawal on one synthetic source.

Keep projection-worker stopped for this serialized exercise. No production files,
no independent human labels, no reuse of exposed holdout tasks.
"""
from datetime import date
import json
from pathlib import Path
import sys
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import httpx
from compliance_agent.access import principal_from_token
from compliance_agent.settings import ROOT,neo4j_driver,neo4j_database
from compliance_agent.knowledge_store import runtime_store
from compliance_agent.knowledge_projection import process_projection,apply_snapshot,assert_marker
from compliance_agent.governance_api import workflow_store


def main():
    tokens=json.loads((ROOT/'data/runtime/access-tokens.local.json').read_text())
    facts=runtime_store();driver=neo4j_driver();database=neo4j_database();checks={}
    def call(path,payload=None,role='admin'):
        with httpx.Client(timeout=100) as client:
            response=client.request('GET' if payload is None else 'POST','http://127.0.0.1:8000'+path,
                json=payload,headers={'X-Compliance-Token':tokens[role]})
            return response.status_code,response.json()
    def marker():
        from compliance_agent.knowledge_projection import MARKER_QUERY
        with driver.session(database=database) as session:return dict(session.run(MARKER_QUERY).single())
    identity=uuid.uuid4().hex[:8];matter='合成一致性事项'+identity
    source=matter+'需提交申请表，由部门负责人审批。'
    before=facts.current();baseline_revision=before['revision']
    try:
        code,created=call('/admin/intake',dict(text='## 合成一致性验收\n'+source,policy_id='POL-CONSISTENCY-'+identity,
            version_id='VER-CONSISTENCY-'+identity,effective_from='2026-01-01',matter=matter));assert code==200
        job=created['jobs'][0]
        code,_=call('/admin/jobs/'+job+'/process',{});assert code==200
        _,item=call('/admin/jobs/'+job,role='compliance');assert item['state']=='pending_review'
        candidate=item['result']['candidate'];clause=candidate['id']
        assert candidate['required_materials']==['申请表'] and '部门负责人' in candidate['approval_roles']
        code,_=call('/admin/jobs/'+job+'/approve',dict(clause=candidate,reason='已知合成资料字段与原文字面一致验收'),role='compliance');assert code==200
        code,package=call('/governance/publication/'+job+'/package',dict(as_of='2026-11-21'));assert code==200
        path='/governance/publication/packages/'+package['id']
        code,created=call(path+'/workflow',{});assert code==200
        token=created['recovery_token'];actor=principal_from_token(tokens['admin']).subject
        for role,revision in [('admin',0),('governance_admin_two',1)]:
            code,_=call(path+'/confirm',dict(expected_revision=revision,reason='已核对合成快照及影响分析'),role=role);assert code==200
        # Actual relational transaction abort between formal fact and outbox.
        try:
            workflow_store().publish(package['id'],token,actor,lambda _:package,
                lambda checked,lease,subject:facts.commit_release(checked,lease,subject,ROOT,fault_before_outbox=True),
                facts.lookup_receipt,publisher_has_lease=True)
        except RuntimeError:pass
        else:raise AssertionError('injected_transaction_did_not_fail')
        checks['fact_outbox_atomic_rollback']=facts.current()['revision']==baseline_revision and facts.lookup_receipt(package['id']) is None
        code,receipt=call(path+'/resume',dict(recovery_token=token));assert code==200
        checks['http_release_commits_fact_before_projection']=receipt.get('commit_store')=='relational_fact' and facts.current()['revision']==baseline_revision+1 and marker()['revision']==baseline_revision
        question=dict(question=matter+'需要什么材料？',as_of='2026-11-21')
        code,answer=call('/ask',question,role='employee')
        checks['pending_projection_blocks_answer']=code==503 and 'evidence' not in answer
        failure=process_projection(facts,driver,database,fail_after=1)
        with driver.session(database=database) as session:
            absent=session.run('MATCH (c:Clause {id:$id}) RETURN count(c) AS count',id=clause).single()['count']==0
        checks['actual_graph_transaction_rollback']=failure['state']=='failed' and absent and marker()['revision']==baseline_revision
        lost=process_projection(facts,driver,database,fault_after_graph_commit=True)
        checks['graph_commit_ack_loss_retryable']=lost['state']=='failed' and marker()['revision']==baseline_revision+1 and not facts.status()['projection_ready']
        recovered=process_projection(facts,driver,database)
        checks['idempotent_graph_receipt_recovered']=recovered.get('idempotent') is True and facts.status()['projection_ready']
        code,answer=call('/ask',question,role='employee')
        checks['real_model_uses_committed_evidence']=code==200 and answer['status']=='answered' and clause in [e['clause_id'] for e in answer['evidence']] and '申请表' in answer['answer']
        snapshot=facts.current()
        # Modify only this exercise's synthetic clause, then repair from facts.
        changed=dict(candidate);changed['required_materials']=['伪造材料']
        with driver.session(database=database) as session:
            session.run('MATCH (c:Clause {id:$id}) SET c.data_json=$data',id=clause,data=json.dumps(changed,ensure_ascii=False)).consume()
        code,answer=call('/ask',question,role='employee')
        checks['synthetic_projection_drift_never_answered']=code!=200 or (answer['status']!='answered' and not answer['evidence'])
        facts.rebuild(actor);repair=process_projection(facts,driver,database)
        code,answer=call('/ask',question,role='employee')
        checks['snapshot_rebuild_repairs_synthetic_drift']=repair['state']=='projected' and code==200 and clause in [e['clause_id'] for e in answer['evidence']]
        code,withdrawal=call('/governance/knowledge/releases/'+package['id']+'/withdraw',dict(expected_revision=snapshot['revision'],reason='合成一致性验收完成撤回本次发布'));assert code==200
        code,answer=call('/ask',question,role='employee')
        checks['withdrawal_immediately_closes_query_visibility']=code==503 and facts.current()['digest']==before['digest']
        process_projection(facts,driver,database)
        late=apply_snapshot(driver,database,snapshot)
        checks['late_old_projection_cannot_replace_new']=late['state']=='superseded' and marker()['revision']==withdrawal['revision']
        assert_marker(driver,database,facts.current())
        code,answer=call('/ask',question,role='employee')
        checks['withdrawn_clause_not_returned_after_sync']=code==200 and clause not in [e['clause_id'] for e in answer['evidence']]
        code,again=call(path+'/resume',dict(recovery_token=token))
        checks['late_resume_keeps_original_receipt_no_reactivation']=code==200 and again==receipt and facts.current()['revision']==withdrawal['revision']
        checks['ordinary_role_cannot_control_projection']=call('/governance/knowledge/rebuild',{},role='employee')[0]==403
        report=dict(passed=all(checks.values()),checks=checks,job_id=job,package_id=package['id'],clause_id=clause,
            starting_revision=baseline_revision,final_revision=facts.current()['revision'],
            scope='actual PostgreSQL and Neo4j transactions; actual HTTP/two scripted admin identities/real model; explicit known synthetic fault fixture; not independent business review')
        (ROOT/'reports/career-knowledge-faults.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report));assert report['passed']
    finally:driver.close()


if __name__=='__main__':main()
