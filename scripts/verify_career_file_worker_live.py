"""Authenticated staged file pipeline, actual worker containers and real model."""
import base64
import json
from pathlib import Path
import subprocess
import uuid
from verify_clean_deployment import command
from verify_career_intake_live import request

ROOT=Path(__file__).resolve().parents[1]


def worker(job):
    return subprocess.Popen(['docker','compose','-f','compose.clean.yml','-f','compose.plan2.yml','--profile','career-worker',
        'run','--rm','--no-deps','worker','python','scripts/career_worker.py','--once','--job',job],cwd=ROOT,
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8')


def finish(process):
    try:process.communicate(timeout=100)
    except subprocess.TimeoutExpired:raise RuntimeError('worker_observation_timeout_handle_retained') from None
    if process.returncode:raise RuntimeError('file_worker_container_failed')


def main():
    tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    code,before=request('/admin/jobs',token=tokens['admin']);assert code==200
    previous={row['id']:(row['state'],row['attempts']) for row in before['jobs']}
    identity=uuid.uuid4().hex[:8];matter='文件后台演示'+identity
    text=matter+'的第一条需提交申请表。\n'+matter+'的第二条也需提交申请表。'
    raw=text.encode()
    payload=dict(filename='known-synthetic.txt',content_base64=base64.b64encode(raw).decode(),policy_id='POL-FILE-WORKER-'+identity,
                 version_id='VER-FILE-WORKER-'+identity,effective_from='2026-01-01',matter=matter)
    code,created=request('/admin/intake/file/queue',payload,tokens['admin']);assert code==200
    job=created['job_id'];checks={}
    code,waiting=request('/admin/jobs/'+job,token=tokens['admin'])
    checks['upload_persists_before_parse']=code==200 and waiting['state']=='queued' and waiting['attempts']==0 and waiting['result'] is None
    first,second=worker(job),worker(job);finish(first);finish(second)
    code,parsed=request('/admin/jobs/'+job,token=tokens['admin'])
    assert code==200 and parsed['state']=='parsed'
    children=parsed['result']['child_jobs']
    checks['two_container_workers_single_parse']=parsed['attempts']==1 and len(children)==2
    again_code,again=request('/admin/intake/file/queue',payload,tokens['admin'])
    checks['duplicate_upload_keeps_parent']=again_code==200 and again['job_id']==job and again['state']=='parsed'
    checks['duplicate_processing_callback_refused']=request('/admin/jobs/'+job+'/process',{},tokens['admin'])[0]==409
    child_workers=[worker(child) for child in children]
    for process in child_workers:finish(process)
    _,final=request('/admin/jobs/'+job,token=tokens['admin'])
    results=[request('/admin/jobs/'+child,token=tokens['compliance'])[1] for child in children]
    checks['parent_receipt_survives_new_workers']=final['result']['child_jobs']==children
    checks['children_real_model_pending_review']=all(row['state']=='pending_review' and row['attempts']==1 for row in results)
    checks['children_linked_and_scoped']=all(row['parent_id']==job and row['managed']==1 and row['result']['candidate']['required_materials']==['申请表'] for row in results)
    checks['no_automatic_approval_or_publication']=all(row['approved'] is None and row['published'] is None for row in results)
    # Cancel a separate known parent before any worker claims it.
    cancel_payload=payload|dict(policy_id='POL-CANCEL-FILE-'+identity,version_id='VER-CANCEL-FILE-'+identity)
    _,cancelled=request('/admin/intake/file/queue',cancel_payload,tokens['admin']);cancel_id=cancelled['job_id']
    code,_=request('/admin/jobs/'+cancel_id+'/cancel',{'reason':'合成文件阶段取消验收'},tokens['admin']);assert code==200
    finish(worker(cancel_id))
    _,cancelled=request('/admin/jobs/'+cancel_id,token=tokens['admin'])
    checks['cancelled_parse_generates_no_children']=cancelled['state']=='cancelled' and cancelled['attempts']==0 and cancelled['result'] is None
    # A parsing error is a persisted stage failure, not an HTTP upload success claim.
    broken_payload=payload|dict(filename='broken.docx',content_base64=base64.b64encode(b'PKinvalid').decode(),version_id='VER-BROKEN-FILE-'+identity)
    _,broken=request('/admin/intake/file/queue',broken_payload,tokens['admin']);broken_id=broken['job_id'];finish(worker(broken_id))
    _,broken=request('/admin/jobs/'+broken_id,token=tokens['admin'])
    checks['parse_failure_explicit_and_persistent']=broken['state']=='failed' and broken['error_code']=='invalid_docx_document'
    code,after=request('/admin/jobs',token=tokens['admin'])
    checks['old_tasks_not_consumed']=code==200 and all(previous[row['id']]==(row['state'],row['attempts']) for row in after['jobs'] if row['id'] in previous)
    report=dict(passed=all(checks.values()),checks=checks,parent_id=job,child_ids=children,cancelled_id=cancel_id,broken_id=broken_id,
        source='explicit known synthetic TXT; two actual parse worker containers and actual model extraction children',
        limitation='Scripted protocol verification, not independent semantic gold or production load')
    (ROOT/'reports/career-file-worker-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report));assert report['passed']


if __name__=='__main__':main()
