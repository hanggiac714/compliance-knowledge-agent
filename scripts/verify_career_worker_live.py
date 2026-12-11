"""One explicit synthetic dispatch to the real optional model worker."""
import json
from pathlib import Path
import subprocess
import uuid
from verify_clean_deployment import command
from verify_career_intake_live import request

ROOT=Path(__file__).resolve().parents[1]


def main():
    tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    code,before=request('/admin/jobs',token=tokens['admin']);assert code==200
    previous={row['id']:(row['state'],row['attempts']) for row in before['jobs']}
    identity=uuid.uuid4().hex[:8];matter='后台工作者演示'+identity
    payload=dict(text='## 合成后台材料\n'+matter+'须提交后台申请表。\n',policy_id='POL-WORKER-'+identity,
                 version_id='VER-WORKER-'+identity,effective_from='2026-01-01',matter=matter)
    code,result=request('/admin/intake',payload,tokens['admin']);assert code==200
    job=result['jobs'][0]
    code,result=request('/admin/jobs/'+job+'/dispatch',{},tokens['admin']);assert code==200
    runner=subprocess.run(['docker','compose','-f','compose.clean.yml','-f','compose.plan2.yml','--profile','career-worker',
        'run','--rm','--no-deps','worker','python','scripts/career_worker.py','--once'],cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
    if runner.returncode:raise RuntimeError('optional_worker_failed')
    code,item=request('/admin/jobs/'+job,token=tokens['compliance'])
    checks=dict(real_model_worker_pending_review=code==200 and item['state']=='pending_review',
                dispatched_managed_flag=item['managed']==1,
                only_one_attempt=item['attempts']==1,
                literal_material=item.get('result',{}).get('candidate',{}).get('required_materials')==['后台申请表'],
                no_publication=item['published'] is None)
    code,after=request('/admin/jobs',token=tokens['admin'])
    checks['previous_jobs_unchanged']=all(previous[row['id']]==(row['state'],row['attempts']) for row in after['jobs'] if row['id'] in previous)
    report=dict(passed=all(checks.values()),checks=checks,job_id=job,
                scope='actual optional worker container and configured model, one new known synthetic job; not a quality benchmark')
    (ROOT/'reports/career-worker-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report));assert report['passed']


if __name__=='__main__':main()
