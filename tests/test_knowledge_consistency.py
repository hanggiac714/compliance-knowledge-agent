from datetime import date
import json
import time
from concurrent.futures import ThreadPoolExecutor
import pytest
from compliance_agent.contracts import PolicyVersion,Clause
from compliance_agent.graph_store import load_default_graph,ComplianceGraph
from compliance_agent.ingestion import IngestionQueue,draft_document
from compliance_agent.publication_review import build_review_package,ReviewPackageStore
from compliance_agent.publication_workflow import PublicationWorkflow,ConfirmationRequest
from compliance_agent.knowledge_store import KnowledgeStore,ProjectionUnavailable
from compliance_agent.projection_guard import ProjectionGuard,MANAGED_QUERIES
from compliance_agent.query_templates import EFFECTIVE_CLAUSES,DEPENDENCIES,RELATIONSHIP_PATHS


def prepared(tmp_path):
    path=tmp_path/'state.db';queue=IngestionQueue(path,tmp_path);flow=PublicationWorkflow(path)
    facts=KnowledgeStore(path);base=load_default_graph().dataset;facts.bootstrap(base)
    task=facts.claim();facts.complete(task['revision'],task['lease'])  # Unit fixture only: no graph.
    source=tmp_path/'synthetic.md';source.write_text('## 演练\n合成新事项需提交申请表。',encoding='utf-8')
    dataset=draft_document(tmp_path,source,PolicyVersion(id='V-TEST',policy_id='P-TEST',status='active',effective_from='2026-01-01'),'合成新事项')
    job=queue.register(dataset)[0]
    queue.process(lambda text:{'facts':[dict(kind='material',value='申请表',quote='申请表')]},job_id=job,limit=1)
    item=queue.get(job)
    assert item['state']=='pending_review'
    queue.approve(job,Clause.model_validate(item['result']['candidate']),'content-reviewer')
    package=build_review_package(queue.get(job),ComplianceGraph(base,date(2026,11,21),'admin'),tmp_path,date(2026,11,21),'admin-one')
    ReviewPackageStore(path).put(package)
    token=flow.create(package,'admin-one')['recovery_token']
    for actor,revision in [('admin-one',0),('admin-two',1)]:
        flow.confirm(package,actor,ConfirmationRequest(expected_revision=revision,reason='已核对本合成审核包'))
    def publish(callback=None,lookup=None):
        return flow.publish(package['id'],token,'admin-one',lambda _:package,
            callback or (lambda p,lease,actor:facts.commit_release(p,lease,actor,tmp_path)),
            lookup or facts.lookup_receipt,publisher_has_lease=True)
    return facts,flow,queue,package,publish


def test_formal_fact_and_outbox_rollback_together(tmp_path):
    facts,flow,queue,package,publish=prepared(tmp_path)
    with pytest.raises(RuntimeError,match='injected_before_outbox'):
        publish(lambda p,lease,actor:facts.commit_release(p,lease,actor,tmp_path,fault_before_outbox=True))
    assert facts.lookup_receipt(package['id']) is None
    assert facts.current()['revision']==1
    with facts.connect() as conn:assert conn.execute('SELECT count(*) FROM knowledge_outbox').fetchone()[0]==1
    receipt=publish()
    assert receipt['revision']==2 and facts.current()['projected_revision']==1
    assert facts.status()['projection_ready'] is False
    assert flow.get(package['id'])['state']=='published'


def test_commit_ack_loss_recovers_fact_without_republication(tmp_path):
    facts,flow,queue,package,publish=prepared(tmp_path)
    def lost(package,lease,actor):
        facts.commit_release(package,lease,actor,tmp_path)
        raise RuntimeError('lost_ack')
    with pytest.raises(RuntimeError):publish(lost)
    receipt=publish(lambda *args:pytest.fail('must recover durable receipt'))
    assert receipt==facts.lookup_receipt(package['id']) and facts.current()['revision']==2


def test_withdrawal_new_revision_and_late_publish_cannot_restore(tmp_path):
    facts,flow,queue,package,publish=prepared(tmp_path);baseline=facts.current()['digest'];receipt=publish()
    with pytest.raises(ValueError):facts.withdraw_latest(package['id'],'admin-two',2,'已核对本次撤回原因')
    result=facts.withdraw_latest(package['id'],'admin-one',2,'已核对本次撤回原因')
    assert result['revision']==3 and facts.current()['digest']==baseline
    assert facts.withdraw_latest(package['id'],'admin-one',2,'再次请求同一个撤回')==result
    assert publish()==receipt and facts.current()['revision']==3
    latest=facts.claim();assert latest['revision']==3
    with facts.connect() as conn:assert conn.execute('SELECT state FROM knowledge_outbox WHERE revision=2').fetchone()[0]=='superseded'


def test_outbox_claim_single_owner_and_expired_owner_fenced(tmp_path):
    facts,_,_,_,publish=prepared(tmp_path);publish()
    with ThreadPoolExecutor(2) as pool:claims=list(pool.map(lambda _:facts.claim(.2),range(2)))
    assert sum(claim is not None for claim in claims)==1
    old=next(claim for claim in claims if claim)
    with pytest.raises(ValueError,match='projection_running'):facts.rebuild('admin-one')
    time.sleep(.25);new=facts.claim()
    assert old['lease']!=new['lease']
    with pytest.raises(ValueError,match='lease_changed'):facts.complete(2,old['lease'])
    facts.complete(2,new['lease']);assert facts.status()['projection_ready']


def test_guard_checks_unchanged_revision_and_exact_clause_content(tmp_path,monkeypatch):
    facts,_,_,_,publish=prepared(tmp_path)
    monkeypatch.setattr('compliance_agent.projection_guard.assert_marker',lambda *args:None)
    guard=ProjectionGuard(None,None,date(2026,11,21),'employee',facts)
    clauses=list(guard.visible.values());rows=[dict(data_json=c.model_dump_json()) for c in clauses]
    guard.validate(EFFECTIVE_CLAUSES,dict(matter=None,limit=1000),rows)
    corrupt=json.loads(rows[0]['data_json']);corrupt['required_materials']=['伪造材料']
    with pytest.raises(ProjectionUnavailable):guard.validate(EFFECTIVE_CLAUSES,dict(matter=None,limit=1000),[dict(data_json=json.dumps(corrupt))]+rows[1:])
    publish()
    with pytest.raises(ProjectionUnavailable,match='knowledge_changed'):guard.assert_current()


def test_managed_templates_tag_sources_and_dependency_targets():
    assert 'target.projection_revision=$projection_revision' in MANAGED_QUERIES[DEPENDENCIES]
    assert 'n.projection_revision=$projection_revision' in MANAGED_QUERIES[RELATIONSHIP_PATHS]
    assert all('snapshot_digest' in text for text in MANAGED_QUERIES.values())


def test_committed_fact_ack_loss_cannot_withdraw_uncommitted_workflow(tmp_path,monkeypatch):
    facts,flow,queue,package,publish=prepared(tmp_path)
    def lost(package,lease,actor):
        facts.commit_release(package,lease,actor,tmp_path)
        raise RuntimeError('lost_ack')
    with pytest.raises(RuntimeError):publish(lost)
    from compliance_agent import governance_api as api
    from compliance_agent.access import Principal
    from fastapi import HTTPException
    from types import SimpleNamespace
    monkeypatch.setattr('compliance_agent.knowledge_store.managed_mode',lambda:True)
    monkeypatch.setattr('compliance_agent.knowledge_store.runtime_store',lambda:facts)
    monkeypatch.setattr(api,'workflow_store',lambda:flow)
    monkeypatch.setattr(api,'package_store',lambda:ReviewPackageStore(facts.path))
    monkeypatch.setattr(api,'neo4j_driver',lambda:SimpleNamespace(close=lambda:None))
    monkeypatch.setattr(api,'revoke_publication',lambda *args:pytest.fail('must not revoke graph after formal commit'))
    with pytest.raises(HTTPException) as error:
        api.withdraw_workflow(package['id'],ConfirmationRequest(expected_revision=flow.get(package['id'])['revision'],reason='正式发布后不能按未发布撤回'),Principal('admin-one','admin'))
    assert error.value.status_code==409 and flow.get(package['id'])['state']=='publish_failed'
    assert publish()==facts.lookup_receipt(package['id'])


def test_formal_commit_rejects_tampered_package(tmp_path):
    facts,_,_,package,publish=prepared(tmp_path)
    tampered=dict(package)|{'payload':dict(package['payload'])|{'reviewer':'forged-reviewer'}}
    with pytest.raises(ValueError,match='immutable_review_package'):
        publish(lambda checked,lease,actor:facts.commit_release(tampered,lease,actor,tmp_path))
    assert facts.current()['revision']==1 and facts.lookup_receipt(package['id']) is None


@pytest.mark.parametrize('size',[1000,5000])
def test_oversize_bootstrap_rejected_before_fact_write(tmp_path,size):
    from compliance_agent.contracts import PolicyDataset
    base=load_default_graph().dataset;clause=base.clauses[0]
    oversized=PolicyDataset(documents=base.documents,versions=base.versions,
        clauses=[clause.model_copy(update={'id':'LARGE-'+str(i)}) for i in range(size)])
    store=KnowledgeStore(tmp_path/'state.db')
    with pytest.raises(ValueError,match='formal_snapshot_budget_exceeded'):store.bootstrap(oversized)
    with store.connect() as conn:assert conn.execute('SELECT count(*) FROM knowledge_snapshots').fetchone()[0]==0

