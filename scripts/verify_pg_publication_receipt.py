"""Existing governed receipt remains identical after SQLite -> PostgreSQL."""
import json
from pathlib import Path
from verify_clean_deployment import command,http
ROOT=Path(__file__).resolve().parents[1]
live=json.loads((ROOT/'reports/advanced-publication-workflow-live.json').read_text(encoding='utf-8'))
private=json.loads((ROOT/'data/runtime/publication-workflow-demo.local.json').read_text(encoding='utf-8'))
tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
path='/governance/publication/packages/'+live['package_id']
status,workflow=http(path+'/workflow',token=tokens['admin'])
checks=dict(two_approvals_preserved=status==200 and workflow['state']=='published' and len(workflow['approvals'])==2,
            no_recovery_secret_in_response=private['recovery_token'] not in json.dumps(workflow))
status,receipt=http(path+'/resume',{'recovery_token':private['recovery_token']},tokens['admin'])
checks['resume_matches_original_graph_receipt']=status==200 and receipt==live['receipt']
status,job=http('/admin/jobs/'+live['job_id'],token=tokens['admin'])
checks['pg_queue_receipt_matches']=status==200 and job['published']==receipt
status,ready=http('/ready');checks['postgres_stack_ready']=status==200 and ready['relational_backend']=='postgres'
report=dict(passed=all(checks.values()),checks=checks,scope='Original known synthetic governed release; no new publication or holdout evaluation')
(ROOT/'reports/career-pg-publication-receipt.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report));assert report['passed']
