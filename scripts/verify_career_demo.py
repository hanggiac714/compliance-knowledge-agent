"""Current live end-to-end demo, scoped to exactly one new known synthetic job."""
from datetime import date
import json
from pathlib import Path
import uuid
from verify_clean_deployment import command
from verify_career_intake_live import request

ROOT=Path(__file__).resolve().parents[1]


def main():
    tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    if 'governance_admin_two' not in tokens:raise RuntimeError('second_project_demo_admin_required')
    suffix=uuid.uuid4().hex[:8];matter='职业计划演示'+suffix
    code,initial=request('/admin/jobs',token=tokens['admin']);assert code==200
    previous={row['id']:(row['state'],row['attempts']) for row in initial['jobs']}
    checks={}
    code,created=request('/admin/intake',dict(text='## 合成审批材料\n'+matter+'须提交演示申请表，由部门负责人审批。\n',
         policy_id='POL-CAREER-DEMO-'+suffix,version_id='VER-CAREER-DEMO-'+suffix,effective_from='2026-01-01',matter=matter),tokens['admin'])
    assert code==200 and len(created['jobs'])==1
    job=created['jobs'][0]
    code,result=request('/admin/jobs/'+job+'/process',{},tokens['admin'])
    checks['targeted_real_model_extraction']=code==200 and result['results'][0]['state']=='pending_review'
    if not checks['targeted_real_model_extraction']:raise RuntimeError('synthetic_model_candidate_not_ready')
    code,item=request('/admin/jobs/'+job,token=tokens['compliance']);candidate=item['result']['candidate']
    checks['candidate_contains_literal_fields']=candidate['approval_roles']==['部门负责人'] and candidate['required_materials']==['演示申请表']
    assert checks['candidate_contains_literal_fields']
    code,_=request('/admin/jobs/'+job+'/approve',{'clause':candidate},tokens['compliance']);assert code==200
    checks['legacy_publish_blocked']=request('/admin/jobs/'+job+'/publish',{},tokens['admin'])[0]==409
    code,package=request('/governance/publication/'+job+'/package',{'as_of':str(date.today())},tokens['admin'])
    assert code==200 and package['payload']['complete']
    prefix='/governance/publication/packages/'+package['id']
    code,begun=request(prefix+'/workflow',{},tokens['admin']);assert code==200
    capability=begun['recovery_token'];assert capability
    revision=begun['workflow']['revision']
    code,first=request(prefix+'/confirm',{'expected_revision':revision,'reason':'演示管理员一核对合成原文和影响'},tokens['admin']);assert code==200
    checks['single_confirmation_not_ready']=first['state']=='awaiting_confirmations'
    code,second=request(prefix+'/confirm',{'expected_revision':first['revision'],'reason':'演示管理员二核对同一发布快照'},tokens['governance_admin_two']);assert code==200
    checks['two_distinct_confirmations_ready']=second['state']=='ready' and len({a['subject'] for a in second['approvals']})==2
    code,receipt=request(prefix+'/resume',{'recovery_token':capability},tokens['admin']);assert code==200
    code,again=request(prefix+'/resume',{'recovery_token':capability},tokens['governance_admin_two'])
    checks['same_transaction_receipt_on_repeat']=code==200 and receipt==again and receipt['status']=='committed'
    code,answer=request('/ask',{'question':matter+'需要哪些材料？'},tokens['employee'])
    checks['published_knowledge_answered']=code==200 and answer['status']=='answered' and '演示申请表' in answer['answer']
    code,after=request('/admin/jobs',token=tokens['admin'])
    checks['unrelated_jobs_not_processed']=code==200 and all(previous[row['id']]==(row['state'],row['attempts']) for row in after['jobs'] if row['id'] in previous)
    report=dict(passed=all(checks.values()),checks=checks,job_id=job,package_id=package['id'],receipt=receipt,
                extraction='real model; new known synthetic source',review='two scripted project identities; not independent human gold',
                query_execution=answer.get('execution'),remaining_job_states_preserved=True)
    (ROOT/'reports/career-e2e-demo.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(passed=report['passed'],checks=checks),ensure_ascii=True));assert report['passed']


if __name__=='__main__':main()
