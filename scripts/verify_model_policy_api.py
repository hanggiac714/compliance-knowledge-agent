"""Current model profile participates in real HTTP QA and role-gated status."""
import json
from pathlib import Path
from verify_clean_deployment import command,http
ROOT=Path(__file__).resolve().parents[1]
tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
status,profile=http('/admin/model/status',token=tokens['admin']);assert status==200
status,answer=http('/ask',{'question':'采购金额20万元需要谁审批？','as_of':'2026-11-21'},tokens['employee'])
checks=dict(actual_qa_with_evidence=status==200 and answer['status']=='answered' and bool(answer['evidence']),
    model_config_bound_to_qa=status==200 and bool(answer['execution']['model_attempts']) and all(a['config_id']==profile['config_id'] for a in answer['execution']['model_attempts']),
    model_calls_within_budget=status==200 and answer['execution']['counts']['model_calls']<=answer['execution']['limits']['model_calls'],
    employee_cannot_read_admin_model_status=http('/admin/model/status',token=tokens['employee'])[0]==403,
    no_endpoint_or_credentials_in_profile=not any(key in profile for key in ['base','key','model','api_key','url']))
report=dict(passed=all(checks.values()),checks=checks,profile=profile,execution=answer.get('execution'),scope='Actual configured primary + managed Neo4j evidence over existing synthetic example; not new holdout or provider comparison')
(ROOT/'reports/career-model-policy-api.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report));assert report['passed']
