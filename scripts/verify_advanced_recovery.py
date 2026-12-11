"""Offline clone into new volumes; source is always restarted, never deleted."""
import json
import subprocess
import time
from pathlib import Path
from urllib.request import Request,urlopen

ROOT=Path(__file__).resolve().parents[1]
PROJECT='compliance-advanced-recovery'


def run(*args):
    result=subprocess.run(list(args),cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
    if result.returncode: raise RuntimeError('recovery_command_failed:'+args[0])
    return result.stdout


def restored(*args):
    return run('docker','compose','-p',PROJECT,'-f','compose.clean.yml','-f','compose.advanced.yml','-f','compose.recovery.yml',*args)


def command(*args):
    return run('docker','compose','-f','compose.clean.yml','-f','compose.advanced.yml',*args)


def http(path,payload=None,token=None):
    headers={'Content-Type':'application/json'}
    if token:headers['X-Compliance-Token']=token
    req=Request('http://127.0.0.1:8028'+path,data=json.dumps(payload).encode() if payload is not None else None,headers=headers)
    with urlopen(req,timeout=30) as response:return json.load(response)


def main():
    tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    original=json.loads((ROOT/'reports/advanced-publication-workflow-live.json').read_text(encoding='utf-8'))
    capability=json.loads((ROOT/'data/runtime/publication-workflow-demo.local.json').read_text(encoding='utf-8'))
    mappings={}
    for service in ['graph','api']:
        container=command('ps','-q',service).strip()
        for mount in json.loads(run('docker','inspect','--format','{{json .Mounts}}',container)):
            if mount['Type']=='volume':mappings[mount['Name']]=mount['Destination']
    # Refuse overwriting an earlier drill, including its retained evidence volumes.
    existing=set(run('docker','volume','ls','--format','{{.Name}}').splitlines())
    targets={source:PROJECT+'_'+source.removeprefix('compliance-clean_') for source in mappings}
    if any(target in existing for target in targets.values()): raise RuntimeError('recovery_volumes_already_exist')
    checks={}
    try:
        command('stop','ui','api','graph')
        for source,target in targets.items():
            run('docker','volume','create',target)
            run('docker','run','--rm','--network','none','--user','0','--entrypoint','cp',
                '-v',source+':/source:ro','-v',target+':/target','compliance-agent:advanced-v1','-a','/source/.','/target/')
        checks['offline_snapshot_to_distinct_volumes']=len(targets)>=5 and not set(targets)&set(targets.values())
    finally:
        # --no-deps preserves the existing import state; no old direct publish calls.
        command('up','-d','--no-deps','graph','api','ui')
    try:
        restored('up','-d','--no-deps','graph')
        for _ in range(30):
            container=restored('ps','-q','graph').strip()
            if run('docker','inspect','--format','{{.State.Health.Status}}',container).strip()=='healthy': break
            time.sleep(1)
        else:raise RuntimeError('restored_graph_not_ready')
        restored('up','-d','--no-deps','api','ui')
        for _ in range(30):
            try:
                ready=http('/ready')
                break
            except Exception:time.sleep(1)
        else:raise RuntimeError('restored_api_not_ready')
        checks['restored_graph_ready']=ready['status']=='ready'
        path='/governance/publication/packages/'+original['package_id']
        workflow=http(path+'/workflow',token=tokens['admin'])
        checks['restored_two_person_approvals']=workflow['state']=='published' and len(workflow['approvals'])==2
        receipt=http(path+'/resume',{'recovery_token':capability['recovery_token']},tokens['admin'])
        checks['restored_resume_same_receipt']=receipt==original['receipt']
        answer=http('/ask',{'question':'采购付款前需要哪些前置条件？'})
        checks['restored_real_model_graph_answer']=answer['status']=='answered' and answer['execution']['counts']['model_calls']>=1
        checks['recovered_fixture_present']=http('/ready')['visible_clauses']>=25
        checks['recovery_ui_ready']=run('docker','inspect','--format','{{.State.Running}}',restored('ps','-q','ui').strip()).strip()=='true'
    finally:
        restored('stop','ui','api','graph')
    report=dict(passed=all(checks.values()),checks=checks,volume_count=len(targets),
                limitation='Offline same-host volume clone; not online backup, cross-region DR or point-in-time recovery.',
                retained='Recovery volumes kept stopped; source stack restarted. Secrets never exported to reports.')
    (ROOT/'reports/advanced-recovery.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True));assert report['passed']


if __name__=='__main__':main()
