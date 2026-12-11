"""Create independent empty volumes, verify the current release, retain stopped state."""
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.request import urlopen
from datetime import date

ROOT=Path(__file__).resolve().parents[1]
PROJECT='compliance-career-acceptance'


def command(*args):
    result=subprocess.run(['docker','compose','-p',PROJECT,'-f','compose.clean.yml','-f','compose.career.yml','-f','compose.career-acceptance.yml',*args],
                           cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
    if result.returncode:raise RuntimeError('career_acceptance_compose_failed')
    return result.stdout


def main():
    existing=subprocess.run(['docker','volume','ls','--format','{{.Name}}'],cwd=ROOT,capture_output=True,text=True,check=True).stdout
    if any(name.startswith(PROJECT+'_') for name in existing.splitlines()):raise RuntimeError('acceptance_volumes_exist_preserve_previous_run')
    checks={}
    os.environ['COMPLIANCE_VERIFY_PROJECT']=PROJECT
    os.environ['COMPLIANCE_VERIFY_BASE_URL']='http://127.0.0.1:8038'
    from verify_career_intake_live import request
    import verify_career_demo
    try:
        command('up','-d')
        for _ in range(45):
            try:
                with urlopen('http://127.0.0.1:8038/ready',timeout=2) as response:ready=json.load(response)
                if ready['status']=='ready':break
            except Exception:time.sleep(1)
        else:raise RuntimeError('fresh_graph_not_ready')
        checks['new_empty_volumes_ready']=True
        command('exec','-T','api','python','scripts/init_identities.py','--runtime')
        tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
        code,impact=request('/governance/impact',{'clause_id':'CLAUSE-CONTRACT-001','as_of':str(date.today())},tokens['compliance'])
        checks['fresh_base_dependency_query']=code==200 and 'CLAUSE-PAYMENT-001' in {r['clause_id'] for r in impact['impacts']}
        code,conflicts=request('/governance/conflicts/scan',{'as_of':str(date.today())},tokens['compliance'])
        checks['fresh_conflict_scan_available']=code==200 and conflicts['complete']
        verify_career_demo.main()
        demo=json.loads((ROOT/'reports/career-e2e-demo.json').read_text(encoding='utf-8'))
        checks['fresh_real_model_governed_demo']=demo['passed']
        command('up','-d','--no-deps','--force-recreate','api','ui')
        code,status=request('/governance/publication/packages/'+demo['package_id']+'/workflow',token=tokens['admin'])
        checks['fresh_restart_preserves_approvals']=code==200 and status['state']=='published' and len(status['approvals'])==2
        code,job=request('/admin/jobs/'+demo['job_id'],token=tokens['admin'])
        checks['fresh_restart_preserves_receipt']=code==200 and job['published']==demo['receipt']
        report=dict(passed=all(checks.values()),checks=checks,project=PROJECT,
                    environment='new independent volumes, actual provider, actual Neo4j, authenticated HTTP',
                    preserved='Stopped volumes retained; primary project stack and old frozen evidence untouched',
                    demo=demo)
        (ROOT/'reports/career-fresh-deployment.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(dict(passed=report['passed'],checks=checks)));assert report['passed']
    finally:
        command('stop','ui','api','graph')


if __name__=='__main__':main()
