"""Check an already-started compose.clean.yml stack. Never prints its tokens."""
import json
import subprocess
import uuid
import os
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError

ROOT=Path(__file__).resolve().parents[1]
BASE='http://127.0.0.1:8018'


def command(*args):
    project=os.getenv('COMPLIANCE_VERIFY_PROJECT','compliance-clean')
    if project not in {'compliance-clean','compliance-career-acceptance'}:raise ValueError('verification_project_not_allowed')
    result=subprocess.run(['docker','compose','-p',project,'-f','compose.clean.yml','-f','compose.career.yml',*args],cwd=ROOT,
        capture_output=True,text=True,encoding='utf-8')
    if result.returncode:raise RuntimeError('compose_operation_failed')
    return result.stdout


def http(path,payload=None,token=None):
    headers={'Content-Type':'application/json'}
    if token:headers['X-Compliance-Token']=token
    request=Request(BASE+path,data=json.dumps(payload).encode() if payload is not None else None,headers=headers)
    try:
        with urlopen(request,timeout=20) as response:return response.status,json.load(response)
    except HTTPError as error:return error.code,json.load(error)


def main():
    checks={}
    inspection=subprocess.run(['docker','run','--rm','--network','none','--entrypoint','python',
        'compliance-agent:midlevel','-c',
        "import json; from pathlib import Path; print(json.dumps({p:Path(p).exists() for p in ['.env','.access-tokens.local.json','data/policies/archive','data/policies/uploads']}))"],
        cwd=ROOT,capture_output=True,text=True,check=True).stdout
    checks['host_secrets_and_private_uploads_not_baked']=not any(json.loads(inspection).values())
    source_mounts=[]
    for service in ['api','ui']:
        container=command('ps','-q',service).strip()
        mounted=json.loads(subprocess.run(['docker','inspect','--format','{{json .Mounts}}',container],
            capture_output=True,check=True).stdout)
        source_mounts.append({row['Destination']:row['Name'] for row in mounted if row['Type']=='volume'
            and row['Destination'] in ['/app/data/policies/uploads','/app/data/policies/archive']})
    checks['shared_persistent_policy_sources']=len(source_mounts[0])==2 and source_mounts[0]==source_mounts[1]
    dependency_check="""import importlib.metadata,json
from pathlib import Path
rows=[line.strip() for line in Path('requirements-linux.lock.txt').read_text().splitlines() if line.strip() and not line.startswith('#')]
print(json.dumps({'matched':all(importlib.metadata.version(line.split('==')[0])==line.split('==')[1] for line in rows),'count':len(rows)}))
"""
    lock=json.loads(command('exec','-T','api','python','-c',dependency_check))
    checks['installed_dependencies_match_lock']=lock['matched'] and lock['count']>0
    checks['dependency_consistency']='No broken requirements found' in command('exec','-T','api','python','-m','pip','check')
    # Fresh stack identity is independent of the host's existing registry.
    setup="""import hashlib,json,secrets
from pathlib import Path
p=Path('data/runtime/access-tokens.local.json'); r=Path('data/runtime/identities.json')
if not p.exists() and not r.exists():
    p.parent.mkdir(parents=True,exist_ok=True)
    tokens={role:secrets.token_urlsafe(32) for role in ['employee','compliance','admin']}
    p.write_text(json.dumps(tokens)); r.write_text(json.dumps({hashlib.sha256(t.encode()).hexdigest():{'subject':'clean-'+role,'role':role} for role,t in tokens.items()}))
print(p.read_text())
"""
    tokens=json.loads(command('exec','-T','api','python','-c',setup))
    status,ready=http('/ready')
    checks['neo4j_readiness']=status==200 and ready['status']=='ready'
    checks['model_configuration_reported']=type(ready['model_configured']) is bool
    _,boundary=http('/ask',{'question':'采购10万元谁审批？','as_of':'2026-06-01'})
    checks['amount_boundary']=boundary['status']=='answered' and {e['clause_id'] for e in boundary['evidence']}=={'CLAUSE-PROC-003'}
    _,history=http('/ask',{'question':'采购9万元谁审批？','as_of':'2025-12-31'})
    checks['historical_version']={e['clause_id'] for e in history['evidence']}=={'CLAUSE-PROC-2025-001'}
    _,denied=http('/ask',{'question':'供应商准入有哪些风险？'})
    checks['public_restricted_denied']=denied['status']=='no_answer' and not denied['evidence']
    _,allowed=http('/ask',{'question':'供应商准入有哪些风险？'},tokens['compliance'])
    checks['authenticated_restricted_allowed']={e['clause_id'] for e in allowed['evidence']}=={'CLAUSE-SUPPLIER-002'}
    session='clean-'+uuid.uuid4().hex
    _,first=http('/ask',{'question':'这个业务需要谁审批？','session_id':session},tokens['employee'])
    _,second=http('/ask',{'question':'采购12万元','session_id':session},tokens['employee'])
    checks['session_clarification_resume']=first['status']=='clarification' and second['status']=='answered'
    status,_=http('/sessions/'+session,token=tokens['compliance'])
    checks['session_cross_identity_denied']=status==403
    _,payment=http('/ask',{'question':'采购付款缺了合同审核可以付款吗？'})
    checks['dependency_query']={e['clause_id'] for e in payment['evidence']}=={'CLAUSE-CONTRACT-001','CLAUSE-PAYMENT-001'}
    status,comparison=http('/compare',{'matter':'采购','before':'2025-12-31','after':'2026-01-01'},tokens['employee'])
    checks['version_compare_http']=status==200
    status,jobs=http('/admin/jobs',token=tokens['admin'])
    checks['management_endpoint']=status==200
    with urlopen('http://127.0.0.1:8518/_stcore/health',timeout=10) as response:
        checks['streamlit_live']=response.status==200
    report={'passed':all(checks.values()),'checks':checks,
        'environment':'isolated Linux Python 3.11 stack, independent compose network and persistent Neo4j/runtime/source volumes',
        'not_proven':['real model extraction or planning','browser review workflow in this fresh stack'],
        'image_id':subprocess.check_output(['docker','image','inspect','compliance-agent:midlevel','--format','{{.Id}}'],text=True).strip()}
    report['locked_package_count']=lock['count']
    (ROOT/'reports/clean-deployment.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))
    if not report['passed']:raise SystemExit(1)

if __name__=='__main__':main()
