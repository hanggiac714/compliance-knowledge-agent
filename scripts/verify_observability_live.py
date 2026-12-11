"""One trace across actual HTTP -> file worker -> model -> release -> graph."""
import base64
import json
from pathlib import Path
import subprocess
import time
import uuid
import httpx
from verify_clean_deployment import command
ROOT=Path(__file__).resolve().parents[1]


def main():
    tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    def call(path,payload=None,role='admin'):
        with httpx.Client(timeout=100) as client:
            response=client.request('GET' if payload is None else 'POST','http://127.0.0.1:8018'+path,
                json=payload,headers={'X-Compliance-Token':tokens[role]})
            return response.status_code,response.json(),response.headers.get('X-Compliance-Trace-ID')
    def worker(job):
        args=['docker','compose','-f','compose.clean.yml','-f','compose.plan2.yml','-f','compose.postgres.yml','-f','compose.knowledge.yml','--profile','career-worker',
            'run','--rm','--no-deps','worker','python','scripts/career_worker.py','--once','--job',job]
        result=subprocess.run(args,cwd=ROOT,capture_output=True,timeout=110)
        if result.returncode:raise RuntimeError('traced_worker_failed')
    identity=uuid.uuid4().hex[:8];matter='合成追踪事项'+identity;source=matter+'需提交申请表，由部门负责人审批。'
    code,created,trace_id=call('/admin/intake/file/queue',dict(filename='trace-synthetic.txt',content_base64=base64.b64encode(source.encode()).decode(),
        policy_id='POL-TRACE-'+identity,version_id='VER-TRACE-'+identity,effective_from='2026-01-01',matter=matter));assert code==200
    parent=created['job_id'];worker(parent)
    _,parsed,_=call('/admin/jobs/'+parent);children=parsed['result']['child_jobs'];assert len(children)==1
    job=children[0];worker(job)
    _,item,_=call('/admin/jobs/'+job,role='compliance');assert item['state']=='pending_review'
    candidate=item['result']['candidate'];assert candidate['required_materials']==['申请表']
    code,_,_=call('/admin/jobs/'+job+'/approve',dict(clause=candidate,reason='已知合成追踪验收字段核对'),role='compliance');assert code==200
    code,package,_=call('/governance/publication/'+job+'/package',dict(as_of='2026-11-21'));assert code==200
    path='/governance/publication/packages/'+package['id']
    code,flow,_=call(path+'/workflow',{});assert code==200
    for role,revision in [('admin',0),('governance_admin_two',1)]:
        code,_,_=call(path+'/confirm',dict(expected_revision=revision,reason='已核对合成追踪发布依据'),role=role);assert code==200
    code,receipt,_=call(path+'/resume',dict(recovery_token=flow['recovery_token']));assert code==200
    deadline=time.time()+90
    while time.time()<deadline:
        _,status,_=call('/governance/knowledge/status')
        if status['projection_ready']:break
        time.sleep(.5)
    else:raise RuntimeError('traced_projection_timeout')
    code,answer,qa_trace_id=call('/ask',dict(question=matter+'需要什么材料？',as_of='2026-11-21'),role='employee')
    assert code==200 and answer['status']=='answered'
    code,trace,_=call('/admin/operations/traces/'+trace_id);assert code==200
    names={row['name'] for row in trace['spans']}
    checks=dict(http_trace_header=bool(trace_id),cross_process_file_model_release_projection=
        {'http.request','ingestion.task','model.request','db.relational','knowledge.publish','knowledge.projection','db.neo4j'}<=names,
        trace_complete=trace['complete'],has_parent_links=all(row['parent_span_id'] for row in trace['spans'] if row['name']!='http.request'),
        raw_source_not_exported=source not in json.dumps(trace,ensure_ascii=False) and flow['recovery_token'] not in json.dumps(trace),
        unknown_price_not_zero=answer['execution']['cost']['amount'] is None and answer['execution']['cost_status']=='unknown_not_priced',
        ordinary_role_denied=call('/admin/operations/traces/'+trace_id,role='employee')[0]==403)
    (ROOT/'reports/career-observability-trace.json').write_text(json.dumps(trace,ensure_ascii=False,indent=2),encoding='utf-8')
    code,withdrawal,_=call('/governance/knowledge/releases/'+package['id']+'/withdraw',dict(expected_revision=receipt['revision'],reason='合成追踪验收结束撤回本次发布'));assert code==200
    deadline=time.time()+90
    while time.time()<deadline:
        _,status,_=call('/governance/knowledge/status')
        if status['projection_ready']:break
        time.sleep(.5)
    else:raise RuntimeError('withdrawal_projection_timeout')
    report=dict(passed=all(checks.values()),checks=checks,trace_id=trace_id,qa_trace_id=qa_trace_id,span_names=sorted(names),span_count=len(trace['spans']),
        parent_id=parent,job_id=job,package_id=package['id'],final_revision=withdrawal['revision'],scope='Actual two file-worker containers, real model, PG, Neo4j, HTTP and persistent projection-worker; scripted known synthetic review, not independent labels')
    (ROOT/'reports/career-observability-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report));assert report['passed']


if __name__=='__main__':main()
