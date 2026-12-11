"""Local executable release CI; no remote writes, secrets or holdout evaluation."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import httpx
from compliance_agent.delivery_gate import evaluate
from compliance_agent.release_artifact import source_state
ROOT=Path(__file__).resolve().parents[1]
CAP=['docker','compose','--env-file','data/runtime/capacity/local.env','-f','compose.capacity.yml']
MAIN=['docker','compose','-f','compose.clean.yml','-f','compose.plan2.yml','-f','compose.postgres.yml','-f','compose.knowledge.yml']


def clean_environment(**extra):
    # Test-only environment must never silently switch a release to lexical.
    env={k:v for k,v in os.environ.items() if not k.startswith(('COMPLIANCE_','NEO4J_'))}
    return env|extra


def run(args,name,env=None):
    result=subprocess.run(args,cwd=ROOT,env=env or clean_environment(),capture_output=True,text=True,encoding='utf-8',errors='replace')
    if result.returncode:
        log=ROOT/'data/runtime/releases/ci-failure.local.txt';log.parent.mkdir(parents=True,exist_ok=True)
        log.write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
        raise RuntimeError('local_ci_step_failed:'+name)
    return result.stdout


def last_json(output):
    for line in reversed(output.splitlines()):
        if line.startswith('{'):return json.loads(line)
    raise ValueError('structured_step_result_required')


def tokens(compose):
    return json.loads(run(compose+['exec','-T','api','python','-c',"from pathlib import Path;print(Path('data/runtime/access-tokens.local.json').read_text())"],'load_local_identity'))


def request(base,path,token,payload=None):
    with httpx.Client(timeout=90) as client:
        response=client.request('GET' if payload is None else 'POST',base+path,json=payload,headers={'X-Compliance-Token':token})
        if response.status_code!=200:raise RuntimeError('release_http_status_'+str(response.status_code))
        return response.json()


def wait_ready(base,token):
    deadline=time.monotonic()+60
    while time.monotonic()<deadline:
        try:
            value=request(base,'/ready',token)
            if value['status']=='ready':return
        except (httpx.HTTPError,RuntimeError):pass
        time.sleep(.5)
    raise RuntimeError('release_dependency_not_ready')


def collect(base,identity,cases,rules,baseline=None,require_priced=False):
    profile=request(base,'/admin/model/status',identity['admin']);rows=[]
    for case in cases:
        value=request(base,'/ask',identity['employee'],dict(question=case['question'],as_of='2026-11-21'))
        execution=value.get('execution',{});usage=execution.get('model_usage',[]);cost=execution.get('cost',{})
        reported=sum(u['total_tokens'] for u in usage) if usage and all(type(u.get('total_tokens')) is int for u in usage) else None
        rows.append(dict(correct=value['status']=='answered' and sorted(e['clause_id'] for e in value['evidence'])==sorted(case['evidence']) and case['answer_contains'] in value['answer'],
            provider=value.get('query_plan',{}).get('provider'),model_calls=execution.get('counts',{}).get('model_calls',0),reported_tokens=reported,
            cost_amount=cost.get('amount'),currency=cost.get('currency'),model_identity_matches=bool(execution.get('model_attempts')) and all(a['config_id']==profile['config_id'] for a in execution['model_attempts'])))
    result=evaluate(rows,rules,baseline,require_priced=require_priced)
    if not all(row['model_identity_matches'] for row in rows):result['passed']=False;result['reasons'].append('model_config_identity_mismatch')
    return result|dict(rows=rows,model_config_id=profile['config_id'],source='known synthetic development cases, not unseen holdout')


def fixture_control(mode='normal',multiplier=1):
    code="import httpx;httpx.post('http://model-fixture:9000/control',json="+repr(dict(mode=mode,usage_multiplier=multiplier,delay=.2))+").raise_for_status()"
    run(CAP+['exec','-T','api','python','-c',code],'fixture_control')


def image_container(compose):
    identity=run(compose+['ps','-q','api'],'container_identity').strip()
    return dict(container_id=identity,image=run(['docker','inspect','--format','{{.Image}}',identity],'running_image').strip())


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--isolated-only',action='store_true');args=parser.parse_args()
    started=datetime.now(timezone.utc).isoformat();stamp=datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')
    reports=ROOT/'reports';reports.mkdir(exist_ok=True)
    rules_path=ROOT/'data/eval/career-release-v1/dev.json';cases=json.loads(rules_path.read_text(encoding='utf-8'));rules=cases['rules']
    # Keep unit environment scoped to this subprocess only.
    run([sys.executable,'-m','pytest','-q','--junitxml=reports/career-ci-unit.xml'],'unit_regression',clean_environment(COMPLIANCE_PLANNER_MODE='lexical'))
    run(['docker','build','-t','compliance-agent:career-plan2-v1','.'],'base_image')
    init_env=clean_environment()
    if args.isolated_only and not (ROOT/'.env').exists():
        init_env.update(COMPLIANCE_LLM_BASE_URL='http://model-fixture:9000/v1',COMPLIANCE_LLM_API_KEY='fixture-known',COMPLIANCE_LLM_MODEL='fixed-capacity-fixture')
    run([sys.executable,'scripts/init_capacity.py'],'capacity_config',init_env)
    run(CAP+['up','-d','--wait','graph','state-db','model-fixture'],'isolated_dependencies')
    # Seed only a new empty capacity environment; preserve existing audit data.
    probe="from compliance_agent.relational import pg_parameters;import psycopg;c=psycopg.connect(**pg_parameters());present=c.execute(\"SELECT to_regclass('public.knowledge_head') IS NOT NULL\").fetchone()[0];print(bool(present and c.execute('SELECT count(*) FROM knowledge_head').fetchone()[0]));c.close()"
    seeded=run(CAP+['run','--rm','--no-deps','api','python','-c',probe],'seed_probe')
    if 'True' not in seeded:run(CAP+['run','--rm','--no-deps','api','python','scripts/seed_capacity.py'],'seed_new_capacity')
    run(CAP+['up','-d','--no-deps','--force-recreate','api'],'candidate_base')
    cap_identity=tokens(CAP);cap_base='http://127.0.0.1:8048';wait_ready(cap_base,cap_identity['admin'])
    migration=last_json(run(CAP+['exec','-T','api','python','scripts/verify_ci_migration.py'],'schema_migration'))
    if not migration['passed']:raise RuntimeError('migration_gate_failed')
    run(CAP+['cp','api:/app/reports/career-ci-migration.json','reports/career-ci-migration.json'],'copy_migration')
    run(CAP+['exec','-T','api','python','scripts/configure_release_prices.py'],'explicit_fixture_prices')
    fixture_control();baseline=collect(cap_base,cap_identity,cases['fixture'],rules,require_priced=True)
    if not baseline['passed']:raise RuntimeError('initial_fixture_gate_failed')
    main_identity=None;primary_before=None
    if not args.isolated_only:
        main_identity=tokens(MAIN)
        primary_before=collect('http://127.0.0.1:8018',main_identity,cases['primary'],rules)
        if not primary_before['passed']:raise RuntimeError('primary_baseline_gate_failed')
    source=source_state();model_ids=[baseline['model_config_id']]+([primary_before['model_config_id']] if primary_before else [])
    images={};manifests={}
    for name in ['a','b']:
        manifest=dict(release_id='career-'+name+'-'+stamp,created_at=started,source_fingerprint=source['fingerprint'],
            rules_sha256=hashlib.sha256(rules_path.read_bytes()).hexdigest(),schema_min=4,schema_max=4,
            supported_model_configs=model_ids,scope='local release protocol; A/B share business source and differ in immutable release metadata')
        folder=ROOT/'data/runtime/release-build'/manifest['release_id'];folder.mkdir(parents=True,exist_ok=False)
        (folder/'manifest.json').write_text(json.dumps(manifest,sort_keys=True),encoding='utf-8')
        image='compliance-agent:'+manifest['release_id']
        run(['docker','build','-f',str(ROOT/'Dockerfile.release'),'-t',image,str(folder)],'release_image_'+name)
        images[name]=image;manifests[name]=manifest
    def deploy(name):
        env=clean_environment(RELEASE_IMAGE=images[name])
        run(CAP+['-f','compose.release-capacity.yml','up','-d','--no-deps','--force-recreate','api'],'activate_'+name,env)
        wait_ready(cap_base,cap_identity['admin'])
        state=request(cap_base,'/admin/release/status',cap_identity['admin'])
        if (state['artifact']['release_id']!=manifests[name]['release_id'] or not state['source_matches'] or not state['schema_compatible'] or not state['model_config_compatible'] or state['planner_mode']!='model'):
            raise RuntimeError('running_artifact_gate_failed')
        return state|image_container(CAP)
    pointer=ROOT/'data/runtime/releases/stable-release.local.json';pointer.parent.mkdir(parents=True,exist_ok=True)
    def promote(name,gate):
        if not gate['passed']:raise RuntimeError('cannot_promote_failed_gate')
        data=dict(image=images[name],manifest=manifests[name],gate=gate)
        temporary=pointer.with_suffix('.tmp');temporary.write_text(json.dumps(data,sort_keys=True),encoding='utf-8');os.replace(temporary,pointer)
    a=deploy('a');good=collect(cap_base,cap_identity,cases['fixture'],rules,baseline,require_priced=True);promote('a',good)
    stable_before=hashlib.sha256(pointer.read_bytes()).hexdigest()
    fixture_control(mode='hidden');bad_quality=collect(cap_base,cap_identity,cases['fixture'],rules,baseline,require_priced=True)
    quality_blocked=not bad_quality['passed'] and 'quality_regression' in bad_quality['reasons'] and hashlib.sha256(pointer.read_bytes()).hexdigest()==stable_before
    fixture_control(multiplier=20);bad_cost=collect(cap_base,cap_identity,cases['fixture'],rules,baseline,require_priced=True)
    cost_blocked=bad_cost['quality']==1 and not bad_cost['passed'] and 'priced_cost_regression' in bad_cost['reasons'] and hashlib.sha256(pointer.read_bytes()).hexdigest()==stable_before
    fixture_control();b=deploy('b');second=collect(cap_base,cap_identity,cases['fixture'],rules,baseline,require_priced=True);promote('b',second)
    created=last_json(run(CAP+['exec','-T','api','python','scripts/rollback_probe.py','--create'],'post_b_data'))
    rolled=deploy('a')
    preserved=last_json(run(CAP+['exec','-T','api','python','scripts/rollback_probe.py'],'rollback_preservation'))
    post_rollback=collect(cap_base,cap_identity,cases['fixture'],rules,baseline,require_priced=True);promote('a',post_rollback)
    for filename in ['career-rollback-before.json','career-rollback-after.json']:
        run(CAP+['cp','api:/app/reports/'+filename,'reports/'+filename],'copy_'+filename)
    primary_after=None;main_release=None
    if not args.isolated_only:
        run(MAIN+['-f','compose.release.yml','up','-d','--no-deps','--force-recreate','api','ui','projection-worker'],'main_good_release',clean_environment(RELEASE_IMAGE=images['a']))
        wait_ready('http://127.0.0.1:8018',main_identity['admin'])
        main_release=request('http://127.0.0.1:8018','/admin/release/status',main_identity['admin'])
        primary_after=collect('http://127.0.0.1:8018',main_identity,cases['primary'],rules,primary_before)
    checks=dict(migration=migration['passed'],good_release=good['passed'],quality_regression_blocked=quality_blocked,cost_regression_blocked=cost_blocked,
        different_actual_images=a['image']!=b['image'],actual_rollback=rolled['image']==a['image'] and rolled['container_id']!=b['container_id'],
        post_b_data_preserved=preserved['passed'],post_rollback_gate=post_rollback['passed'],
        primary_model_gate=args.isolated_only or primary_after['passed'],main_artifact=args.isolated_only or (main_release['source_matches'] and main_release['planner_mode']=='model' and main_release['artifact']['release_id']==manifests['a']['release_id']))
    report=dict(passed=all(checks.values()),checks=checks,scope='isolated_local_ci' if args.isolated_only else 'local_ci_with_actual_primary_and_main_release',
        remote_ci_executed=False,started_at=started,source_fingerprint=source['fingerprint'],rules_sha256=hashlib.sha256(rules_path.read_bytes()).hexdigest(),
        images=images,baseline=baseline,good=good,rejected_quality=bad_quality,rejected_cost=bad_cost,release_a=a,release_b=b,rollback=rolled,
        preserved=preserved,primary_before=primary_before,primary_after=primary_after,main_release=main_release,
        limitations=['Fixture prices are test rates, not vendor bills.','Actual primary price unknown: usage budget enforced, no claim of priced primary cost approval.','A/B share business code; real image rollback tests compatibility, not a fabricated production incident.'])
    (reports/'career-release-ci.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(passed=report['passed'],checks=checks,images=images,scope=report['scope'])));assert report['passed']
    run(CAP+['stop'],'stop_isolated_ci')


if __name__=='__main__':main()
