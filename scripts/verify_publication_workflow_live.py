"""Governed release of one recorded synthetic source, never arbitrary queued work.

Creates one project-local synthetic second-admin identity for separation testing.
Private tokens are captured in memory and written only to ignored runtime files.
"""
import json
from pathlib import Path
from verify_clean_deployment import command, http

ROOT = Path(__file__).resolve().parents[1]


def main():
    setup = """import json,secrets,hashlib
from pathlib import Path
p=Path('data/runtime/access-tokens.local.json');r=Path('data/runtime/identities.json')
tokens=json.loads(p.read_text());registry=json.loads(r.read_text())
if 'governance_admin_two' not in tokens:
 tokens['governance_admin_two']=secrets.token_urlsafe(32)
 registry[hashlib.sha256(tokens['governance_admin_two'].encode()).hexdigest()]={'subject':'synthetic-governance-admin-two','role':'admin'}
 p.write_text(json.dumps(tokens));r.write_text(json.dumps(registry))
print(json.dumps(tokens))
"""
    tokens = json.loads(command('exec','-T','api','python','-c',setup))
    live = json.loads((ROOT/'reports/advanced-publication-package-live.json').read_text(encoding='utf-8'))
    identity, job = live['package_id'], live['job_id']
    prefix = '/governance/publication/packages/'+identity
    checks = {}
    status, old = http('/admin/jobs/'+job+'/publish', {}, tokens['admin'])
    checks['legacy_endpoint_cannot_publish_unconfirmed_job'] = status == 409
    status, result = http(prefix+'/workflow', {}, tokens['admin'])
    assert status == 200
    token = result['recovery_token']
    secret_path = ROOT/'data/runtime/publication-workflow-demo.local.json'
    if token:
        secret_path.write_text(json.dumps({'recovery_token': token, 'package_id': identity}), encoding='utf-8')
    else:
        token = json.loads(secret_path.read_text(encoding='utf-8'))['recovery_token']
    status, result = http(prefix+'/confirm', {'expected_revision': 0,'reason':'已核对合成制度原文、影响路径及候选差异'}, tokens['admin'])
    assert status == 200
    checks['one_confirmation_not_ready'] = result['state'] == 'awaiting_confirmations'
    status, _ = http(prefix+'/confirm', {'expected_revision':1,'reason':'同一人重复确认应被拒绝'}, tokens['admin'])
    checks['same_subject_cannot_confirm_twice'] = status == 409
    status, result = http(prefix+'/confirm', {'expected_revision':1,'reason':'第二位独立合成审核身份完成发布前复核'}, tokens['governance_admin_two'])
    checks['independent_second_confirmation_ready'] = status == 200 and result['state'] == 'ready'
    status, _ = http(prefix+'/resume', {'recovery_token':'invalid-but-long-enough-capability'}, tokens['admin'])
    checks['wrong_recovery_token_rejected'] = status == 409
    status, receipt = http(prefix+'/resume', {'recovery_token':token}, tokens['governance_admin_two'])
    assert status == 200
    checks['graph_transaction_committed'] = receipt['status'] == 'committed' and receipt['publication_id'] == identity
    status, repeated = http(prefix+'/resume', {'recovery_token':token}, tokens['admin'])
    checks['repeat_resume_returns_same_receipt'] = status == 200 and repeated == receipt
    status, detail = http('/admin/jobs/'+job, token=tokens['admin'])
    checks['ingestion_queue_reconciled'] = status == 200 and detail['state'] == 'published' and detail['published'] == receipt
    status, result = http('/ask', {'question': '联调演示申请31d4c52f需要哪些材料？'}, tokens['employee'])
    checks['real_model_can_query_governed_synthetic_publication'] = status == 200 and result['status'] == 'answered' and '联调申请表' in result['answer']
    status, workflow = http(prefix+'/workflow', token=tokens['admin'])
    checks['workflow_has_audited_two_subjects'] = status == 200 and len({x['subject'] for x in workflow['approvals']}) == 2 and workflow['events'][-1]['event'] == 'published'
    checks['capability_not_in_status_or_receipt'] = token not in json.dumps(workflow) and token not in json.dumps(receipt)
    report = {'passed':all(checks.values()),'checks':checks,'package_id':identity,'job_id':job,
              'receipt':receipt,'environment':'live HTTP, real independent Neo4j, configured real model query',
              'review_scope':'two scripted local identities confirm a previously reviewed known synthetic source; not independent human review quality',
              'limitations':['Raw filesystem/database administrators remain trusted operators.',
                             'Graph writer lock covers project importers, not out-of-band direct Cypher writers.']}
    (ROOT/'reports/advanced-publication-workflow-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))
    assert report['passed']


if __name__ == '__main__':
    main()
