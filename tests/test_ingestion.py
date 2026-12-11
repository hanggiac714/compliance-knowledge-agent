import json
from pathlib import Path
import shutil
import pytest
from compliance_agent.contracts import Clause
from compliance_agent.graph_store import load_default_graph
from compliance_agent.ingestion import IngestionQueue
from compliance_agent.ingestion import draft_document
from compliance_agent.contracts import PolicyVersion


@pytest.fixture
def setup_queue(tmp_path):
    dataset=load_default_graph().dataset
    root=Path(__file__).parents[1]
    for doc in dataset.documents:
        target=tmp_path/doc.uri
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(root/doc.uri,target)
    queue=IngestionQueue(tmp_path/'queue.sqlite3',tmp_path)
    jobs=queue.register(dataset)
    return queue,jobs,dataset


def fixture_extractor(text):
    return {'facts':[{'kind':'role','value':'部门负责人','quote':'部门负责人'}]}


def first_pending(queue,jobs):
    queue.process(fixture_extractor,limit=1)
    item=queue.get(jobs[0])
    candidate=Clause.model_validate(item['result']['candidate'])
    # Reviewer restores the source-grounded threshold omitted by this role-only fixture.
    original=Clause.model_validate(item['snapshot']['clauses'][0])
    return candidate.model_copy(update={'amount_condition':original.amount_condition})


def test_duplicate_intake_and_publication_require_review(setup_queue):
    queue,jobs,data=setup_queue
    assert queue.register(data)==jobs
    assert len(queue.list_jobs())==len(data.clauses)
    with pytest.raises(ValueError,match='human_approval_required'):
        queue.publish(jobs[0],lambda dataset: {'status':'committed'})
    reviewed=first_pending(queue,jobs)
    queue.approve(jobs[0],reviewed,'test-reviewer',reason='Restore source-grounded threshold omitted by role-only fixture')
    calls=[]
    def publisher(dataset):
        calls.append(dataset)
        return {'status':'committed','clauses':1}
    result=queue.publish(jobs[0],publisher)
    assert queue.publish(jobs[0],publisher)==result
    assert len(calls)==1
    assert calls[0].clauses[0].approval_roles==['部门负责人']
    assert queue.get(jobs[0])['state']=='published'


def test_targeted_processing_does_not_consume_other_jobs(setup_queue):
    queue,jobs,_=setup_queue
    target=jobs[1]
    queue.process(lambda text:{'facts':[]},limit=1,job_id=target)
    assert queue.get(target)['state']=='pending_review'
    assert queue.get(jobs[0])['state']=='queued' and queue.get(jobs[0])['attempts']==0


def test_legacy_snapshot_missing_new_location_fields_still_reviewable(setup_queue):
    queue,jobs,_=setup_queue
    queue.process(lambda text:{'facts':[]},limit=1,job_id=jobs[0])
    item=queue.get(jobs[0]);snapshot=item['snapshot']
    snapshot['clauses'][0]['location']={key:value for key,value in snapshot['clauses'][0]['location'].items() if key in {'line_start','line_end'}}
    with queue.connect() as conn:
        conn.execute('UPDATE jobs SET snapshot=? WHERE id=?',(json.dumps(snapshot,ensure_ascii=False),jobs[0]))
    candidate=Clause.model_validate(queue.get(jobs[0])['result']['candidate'])
    original=Clause.model_validate(snapshot['clauses'][0])
    candidate=candidate.model_copy(update={'amount_condition':original.amount_condition})
    assert queue.approve(jobs[0],candidate,'reviewer',reason='恢复原文中的金额边界')['state']=='approved'


def test_failed_extraction_resumes_without_reprocessing_success(setup_queue):
    queue,jobs,data=setup_queue
    def fail(text):raise TimeoutError('sensitive remote failure')
    assert queue.process(fail,limit=1)[0]['state']=='failed'
    assert queue.get(jobs[0])['error_type']=='TimeoutError'
    queue.process(fixture_extractor,limit=2,retry_failed=True)
    assert queue.get(jobs[0])['state']=='pending_review'
    assert queue.get(jobs[0])['attempts']==2
    assert queue.get(jobs[1])['attempts']==1
    assert 'sensitive remote failure' not in json.dumps(queue.list_jobs())


def test_ungrounded_payload_cannot_be_approved(setup_queue):
    queue,jobs,data=setup_queue
    queue.process(lambda text:{'facts':[{'kind':'role','value':'虚构人物','quote':'虚构人物审批'}]},limit=1)
    assert queue.get(jobs[0])['state']=='rejected'
    assert queue.replay(jobs[0])['status']=='rejected'
    with pytest.raises(ValueError,match='not_pending_review'):
        queue.approve(jobs[0],data.clauses[0],'reviewer')


def test_changed_source_or_tampered_review_blocks_publication(setup_queue):
    queue,jobs,data=setup_queue
    reviewed=first_pending(queue,jobs)
    queue.approve(jobs[0],reviewed,'reviewer',reason='Restore source-grounded threshold omitted by role-only fixture')
    path=queue.root/queue.get(jobs[0])['snapshot']['documents'][0]['uri']
    path.write_text('changed source',encoding='utf-8')
    with pytest.raises(ValueError,match='source_changed_after_review'):
        queue.publish(jobs[0],lambda dataset: pytest.fail('must not publish'))


def test_failed_publish_keeps_review_and_can_retry(setup_queue):
    queue,jobs,data=setup_queue
    reviewed=first_pending(queue,jobs)
    queue.approve(jobs[0],reviewed,'reviewer',reason='Restore source-grounded threshold omitted by role-only fixture')
    def unavailable(dataset):raise ConnectionError('unavailable')
    with pytest.raises(ConnectionError):queue.publish(jobs[0],unavailable)
    assert queue.get(jobs[0])['state']=='publish_failed'
    assert queue.get(jobs[0])['reviewer']=='reviewer'
    queue.publish(jobs[0],lambda dataset:{'status':'committed'})
    assert queue.get(jobs[0])['state']=='published'


def test_review_cannot_elevate_access_or_invent_fields(setup_queue):
    queue,jobs,data=setup_queue
    reviewed=first_pending(queue,jobs)
    reviewed.allowed_roles=['admin']
    with pytest.raises(ValueError,match='cannot_change_source_or_access'):
        queue.approve(jobs[0],reviewed,'reviewer',reason='Restore source-grounded threshold omitted by role-only fixture')


def test_extraction_attempts_are_bounded(setup_queue):
    queue,jobs,data=setup_queue
    def fail(text):raise TimeoutError()
    for _ in range(4):queue.process(fail,limit=1,retry_failed=True)
    assert queue.get(jobs[0])['attempts']==3
    assert queue.get(jobs[0])['state']=='failed'


def test_failed_output_can_be_replayed_after_human_requested_retry(setup_queue):
    queue,jobs,data=setup_queue
    queue.process(lambda text:{'facts':[{'kind':'role','value':'虚构','quote':'虚构'}]},limit=1)
    queue.retry(jobs[0],'reviewer')
    queue.process(fixture_extractor,limit=1)
    assert queue.get(jobs[0])['state']=='pending_review'
    assert queue.replay(jobs[0],attempt=1)['status']=='rejected'
    assert queue.replay(jobs[0],attempt=2)['status']=='pending_review'


def test_new_multiline_document_can_enter_review_flow(tmp_path):
    source=tmp_path/'new-policy.md'
    source.write_text('# 新制度\n## 审批\n必须由财务审核。\n\n应提交发票。\n',encoding='utf-8')
    version=PolicyVersion(id='VNEW',policy_id='PNEW',effective_from='2026-01-01',status='active')
    dataset=draft_document(tmp_path,source,version,'新事项')
    assert dataset.clauses[0].text=='必须由财务审核。\n\n应提交发票。'
    queue=IngestionQueue(tmp_path/'queue.sqlite3',tmp_path)
    job=queue.register(dataset)[0]
    queue.process(lambda text:{'facts':[{'kind':'role','value':'财务','quote':'财务审核'}]},limit=1)
    candidate=Clause.model_validate(queue.get(job)['result']['candidate'])
    assert candidate.approval_roles==['财务']
    queue.approve(job,candidate,'reviewer')
    assert queue.get(job)['state']=='approved'


def test_review_source_is_content_addressed_and_survives_upload_edit(setup_queue):
    queue,jobs,data=setup_queue
    reviewed=first_pending(queue,jobs)
    queue.approve(jobs[0],reviewed,'reviewer',reason='Restore source-grounded threshold omitted by role-only fixture')
    (queue.root/data.documents[0].uri).write_text('new upload contents',encoding='utf-8')
    result=queue.publish(jobs[0],lambda dataset:{'status':'committed'})
    assert result['status']=='committed'
    assert '/archive/' in queue.get(jobs[0])['snapshot']['documents'][0]['uri']


def test_review_cannot_erase_known_department_restriction(setup_queue):
    queue,jobs,data=setup_queue
    target=next(j for j in jobs if queue.get(j)['snapshot']['clauses'][0]['id']=='CLAUSE-PROC-SCOPE-001')
    queue.process(lambda text:{'facts':[]},limit=len(jobs))
    candidate=Clause.model_validate(queue.get(target)['result']['candidate'])
    with pytest.raises(ValueError,match='known_applicability'):
        queue.approve(target,candidate.model_copy(update={'applicable_departments':[]}),'reviewer')
    queue.approve(target,candidate,'reviewer')
    assert queue.get(target)['state']=='approved'
