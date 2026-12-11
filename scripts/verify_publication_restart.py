"""Check real persisted approvals, receipt and capability after API/UI recreation."""
import hashlib
import json
from pathlib import Path
from verify_clean_deployment import command,http

ROOT=Path(__file__).resolve().parents[1]


def main():
    live=json.loads((ROOT/'reports/advanced-publication-workflow-live.json').read_text(encoding='utf-8'))
    private=json.loads((ROOT/'data/runtime/publication-workflow-demo.local.json').read_text(encoding='utf-8'))
    tokens=json.loads(command('exec','-T','api','python','-c',
        "from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    path='/governance/publication/packages/'+live['package_id']
    status,workflow=http(path+'/workflow',token=tokens['admin'])
    checks={'two_confirmations_and_published_state_persisted':status==200 and workflow['state']=='published' and len(workflow['approvals'])==2,
            'private_capability_not_in_workflow':private['recovery_token'] not in json.dumps(workflow)}
    status,receipt=http(path+'/resume',{'recovery_token':private['recovery_token']},tokens['admin'])
    checks['restart_resume_returns_original_graph_receipt']=status==200 and receipt==live['receipt']
    status,job=http('/admin/jobs/'+live['job_id'],token=tokens['admin'])
    checks['queue_receipt_still_matches']=status==200 and job['published']==receipt
    status,_=http('/ready');checks['stack_ready']=status==200
    files=[*ROOT.joinpath('src').rglob('*.py'),ROOT/'app.py',ROOT/'compose.advanced.yml']
    hashes={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    report={'passed':all(checks.values()),'checks':checks,'source_fingerprint':hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest(),
            'scope':'C02-C04 durable governed release; not final advanced acceptance'}
    (ROOT/'reports/advanced-publication-restart.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True));assert report['passed']


if __name__=='__main__':main()
