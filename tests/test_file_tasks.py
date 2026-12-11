import base64
import json
import time
from pathlib import Path
from threading import Event,Thread
import pytest
from compliance_agent.ingestion import IngestionQueue
from compliance_agent.contracts import PolicyVersion


RAW='合成事项甲需提交申请表。\n合成事项乙需提交申请表。'.encode()
VERSION=PolicyVersion(id='V1',policy_id='P1',effective_from='2026-01-01',status='active')


def parent(queue,raw=RAW,**kwargs):
    return queue.register_file('synthetic.txt',raw,VERSION,'合成事项',['employee','compliance'],'synthetic-admin',**kwargs)['id']


def no_model(text):pytest.fail('parsing must not invoke model')


def test_registration_is_durable_without_parsing_and_stable(tmp_path,monkeypatch):
    queue=IngestionQueue(tmp_path/'q.sqlite3',tmp_path)
    monkeypatch.setattr(queue,'_parse_file',lambda *_:pytest.fail('upload must only enqueue'))
    job=parent(queue)
    assert parent(queue)==job and queue.get(job)['attempts']==0
    assert queue.get(job)['task_kind']=='file_parse'
    assert len(IngestionQueue(queue.path,tmp_path).list_jobs())==1


def test_parser_receipt_and_children_survive_restart_without_duplicates(tmp_path):
    queue=IngestionQueue(tmp_path/'q.sqlite3',tmp_path);job=parent(queue)
    assert queue.process(no_model,limit=1,job_id=job)[0]['state']=='parsed'
    children=queue.get(job)['result']['child_jobs']
    assert len(children)==2
    assert all(queue.get(child)['managed']==1 and queue.get(child)['parent_id']==job for child in children)
    restarted=IngestionQueue(queue.path,tmp_path)
    assert parent(restarted)==job and restarted.process(no_model,limit=1,job_id=job)==[]
    assert restarted.replay(job)['child_jobs']==children
    assert len(restarted.list_jobs())==3


def test_child_rows_rollback_with_parent_receipt_on_commit_failure(tmp_path,monkeypatch):
    queue=IngestionQueue(tmp_path/'q.sqlite3',tmp_path);job=parent(queue)
    original=queue._register_prepared
    def fail_after_children(*args,**kwargs):
        original(*args,**kwargs)
        raise RuntimeError('synthetic_transaction_failure')
    monkeypatch.setattr(queue,'_register_prepared',fail_after_children)
    with pytest.raises(RuntimeError,match='transaction_failure'):queue.process(no_model,limit=1,job_id=job)
    assert len(queue.list_jobs())==1 and queue.get(job)['result'] is None
    with queue.connect() as conn:conn.execute('UPDATE jobs SET lease_until=0 WHERE id=?',(job,))
    monkeypatch.setattr(queue,'_register_prepared',original)
    queue.process(no_model,limit=1,job_id=job)
    assert queue.get(job)['state']=='parsed' and len(queue.list_jobs())==3
    assert queue.get(job)['attempts']==2


def test_cancel_while_parsing_commits_no_children(tmp_path,monkeypatch):
    queue=IngestionQueue(tmp_path/'q.sqlite3',tmp_path);job=parent(queue)
    entered,release=Event(),Event();original=queue._parse_file
    def blocking(snapshot):
        entered.set();assert release.wait(5);return original(snapshot)
    monkeypatch.setattr(queue,'_parse_file',blocking)
    results=[];thread=Thread(target=lambda:results.extend(queue.process(no_model,limit=1,job_id=job)))
    thread.start()
    try:
        assert entered.wait(5)
        queue.cancel(job,'synthetic-admin','取消解析验收')
    finally:release.set();thread.join(5)
    assert not thread.is_alive() and results[0]['state']=='cancelled'
    assert len(queue.list_jobs())==1 and queue.get(job)['result'] is None


def test_parse_failure_classification_and_no_model_required(tmp_path):
    queue=IngestionQueue(tmp_path/'q.sqlite3',tmp_path)
    job=queue.register_file('broken.docx',b'PKinvalid',VERSION,'事项',['employee'],'admin')['id']
    queue.process(no_model,limit=1,job_id=job,task_kinds=['file_parse'])
    assert queue.get(job)['error_type']=='DocumentError'
    assert queue.get(job)['error_code']=='invalid_docx_document'
    assert len(queue.list_jobs())==1


def test_parse_only_keeps_children_undispatched(tmp_path):
    queue=IngestionQueue(tmp_path/'q.sqlite3',tmp_path);job=parent(queue,extract_after_parse=False)
    queue.process(no_model,limit=1,job_id=job)
    children=queue.get(job)['result']['child_jobs']
    assert all(queue.get(child)['managed']==0 for child in children)
    assert queue.process(no_model,limit=1,managed_only=True)==[]


def test_timeout_retry_is_bounded_and_attempts_remain(tmp_path):
    queue=IngestionQueue(tmp_path/'q.sqlite3',tmp_path);job=parent(queue)
    queue.process(no_model,limit=1,job_id=job)
    child=queue.get(job)['result']['child_jobs'][0]
    def timeout(_):raise TimeoutError('synthetic_model_timeout')
    queue.process(timeout,limit=1,job_id=child,auto_retry=True)
    assert queue.get(child)['state']=='queued' and queue.get(child)['next_attempt_at']>time.time()
    with queue.connect() as conn:conn.execute('UPDATE jobs SET next_attempt_at=0 WHERE id=?',(child,))
    queue.process(lambda text:{'facts':[{'kind':'material','value':'申请表','quote':'提交申请表'}]},limit=1,job_id=child)
    assert queue.get(child)['state']=='pending_review' and queue.get(child)['attempts']==2
    assert queue.history(child)['attempts'][0]['error_type']=='TimeoutError'


def test_queue_api_auth_and_source_download(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from compliance_agent import admin_api
    from compliance_agent.api import app
    from compliance_agent.access import Principal
    queue=IngestionQueue(tmp_path/'q.sqlite3',tmp_path)
    monkeypatch.setattr(admin_api,'ROOT',tmp_path);monkeypatch.setattr(admin_api,'queue',lambda:queue)
    app.dependency_overrides[admin_api.reviewer]=lambda:Principal(subject='synthetic-admin',role='admin')
    client=TestClient(app)
    body=dict(filename='synthetic.txt',content_base64=base64.b64encode(RAW).decode(),policy_id='P1',version_id='V1',
              effective_from='2026-01-01',matter='合成事项')
    try:
        result=client.post('/admin/intake/file/queue',json=body)
        assert result.status_code==200,result.text
        job=result.json()['job_id']
        assert client.post('/admin/intake/file/queue',json=body).json()['job_id']==job
        assert client.get('/admin/jobs/'+job+'/source').content==RAW
        app.dependency_overrides[admin_api.reviewer]=lambda:Principal(subject='synthetic-reviewer',role='compliance')
        assert client.post('/admin/intake/file/queue',json=body).status_code==403
    finally:app.dependency_overrides.pop(admin_api.reviewer,None)
