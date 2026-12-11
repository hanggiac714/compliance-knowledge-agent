"""Stage one synthetic document through live API and real extraction; never approve."""
import hashlib
import json
import uuid
from pathlib import Path
from verify_clean_deployment import command,http

ROOT=Path(__file__).resolve().parents[1]


def main():
    credentials=json.loads(command('exec','-T','api','python','-c',
        "from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    status,jobs=http('/admin/jobs',token=credentials['admin'])
    if status!=200 or any(row['state']=='queued' for row in jobs['jobs']):
        raise SystemExit('Existing queued tasks or management unavailable; nothing staged.')
    identity=uuid.uuid4().hex[:8]
    matter='联调演示申请'+identity
    source='# 真实模型联调合成制度\n\n## 申请材料与审批\n\n'+matter+'须提交联调申请表，由部门负责人审批。\n'
    status,registered=http('/admin/intake',{'text':source,'policy_id':'POL-REAL-MODEL-'+identity,
        'version_id':'VER-REAL-MODEL-'+identity,'effective_from':'2026-01-01','matter':matter},credentials['admin'])
    if status!=200:raise SystemExit('Synthetic intake was rejected.')
    job=registered['jobs'][0]
    # The live API calls this project's configured provider. No fixture injection.
    status,processed=http('/admin/process?limit=1',{},credentials['admin'])
    status,detail=http('/admin/jobs/'+job,token=credentials['compliance'])
    if status!=200:raise SystemExit('Unable to read staged job.')
    candidate=(detail.get('result') or {}).get('candidate') or {}
    checks={'real_extraction_pending_review':detail['state']=='pending_review',
        'expected_material_grounded':candidate.get('required_materials')==['联调申请表'],
        'expected_role_grounded':candidate.get('approval_roles')==['部门负责人'],
        'not_approved_or_published':detail.get('approved') is None and detail.get('published') is None}
    report={'passed':all(checks.values()),'checks':checks,'job_id':job,'matter':matter,
        'source_sha256':hashlib.sha256(source.encode()).hexdigest(),'state':detail['state'],
        'extraction':'real_project_chat_model_via_live_HTTP_API',
        'scope':'synthetic document staged for human review; not approved or published'}
    (ROOT/'reports/real-extraction-intake.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))
    if not report['passed']:raise SystemExit(1)


if __name__=='__main__':main()
