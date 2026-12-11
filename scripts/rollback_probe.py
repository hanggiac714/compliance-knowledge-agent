"""Create after-B data and verify it survives an actual API image rollback."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import httpx
from compliance_agent.settings import ROOT
from compliance_agent.admin_api import queue


def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--create',action='store_true');args=parser.parse_args()
    tokens=json.loads((ROOT/'data/runtime/access-tokens.local.json').read_text())
    path=ROOT/'data/runtime/releases/rollback-probe.local.json';path.parent.mkdir(parents=True,exist_ok=True)
    def call(url,payload=None,role='admin'):
        with httpx.Client(timeout=60) as client:
            response=client.request('GET' if payload is None else 'POST','http://127.0.0.1:8000'+url,
                json=payload,headers={'X-Compliance-Token':tokens[role]})
            response.raise_for_status();return response.json()
    if args.create:
        sid='rollback-session-'+uuid.uuid4().hex
        call('/ask',dict(question='容量事项000需要什么材料？',session_id=sid,as_of='2026-11-21'),role='employee')
        job=call('/admin/intake',dict(text='## 回滚合成记录\n回滚合成事项必须提交申请表。',policy_id='POL-ROLLBACK-'+uuid.uuid4().hex,
            version_id='VER-ROLLBACK-'+uuid.uuid4().hex,effective_from='2026-01-01',matter='回滚合成事项'))['jobs'][0]
        tasks=queue();tasks.process(lambda text:{'facts':[dict(kind='material',value='申请表',quote='申请表')]},limit=1,job_id=job)
        candidate=tasks.get(job)['result']['candidate']
        call('/admin/jobs/'+job+'/approve',dict(clause=candidate,reason='合成回滚验证原文字面核对'),role='compliance')
        package=call('/governance/publication/'+job+'/package',dict(as_of='2026-11-21'))
        endpoint='/governance/publication/packages/'+package['id']
        call(endpoint+'/workflow',{})
        call(endpoint+'/confirm',dict(expected_revision=0,reason='回滚前新增的第一次确认'))
        record=dict(session_id=sid,job_id=job,package_id=package['id'])
    else:record=json.loads(path.read_text())
    state=dict(session=call('/sessions/'+record['session_id'],role='employee'),job=call('/admin/jobs/'+record['job_id']),
        workflow=call('/governance/publication/packages/'+record['package_id']+'/workflow'))
    value=digest(state)
    if args.create:
        record['state_sha256']=value;path.write_text(json.dumps(record),encoding='utf-8')
        report=dict(created_after_new_release=True,state_sha256=value,turns=len(state['session']['turns']),
            workflow_state=state['workflow']['state'],workflow_revision=state['workflow']['revision'],events=len(state['workflow']['events']))
        (ROOT/'reports/career-rollback-before.json').write_text(json.dumps(report,indent=2))
    else:
        checks=dict(exact_state_preserved=value==record['state_sha256'],new_session_retained=len(state['session']['turns'])==1,
            approved_job_retained=state['job']['state']=='approved',one_confirmation_retained=state['workflow']['revision']==1,
            events_retained=len(state['workflow']['events'])==2)
        report=dict(passed=all(checks.values()),checks=checks,state_sha256=value)
        (ROOT/'reports/career-rollback-after.json').write_text(json.dumps(report,indent=2));assert report['passed']
    print(json.dumps(report))


if __name__=='__main__':main()
