"""Bounded admin HTTP reconciliation of the current managed snapshot."""
import json
from pathlib import Path
from verify_clean_deployment import command,http
ROOT=Path(__file__).resolve().parents[1]
tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
status,result=http('/governance/knowledge/reconcile',token=tokens['admin'])
report=dict(passed=status==200 and result.get('consistent') is True,http_status=status,result=result)
(ROOT/'reports/career-knowledge-reconciliation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report));assert report['passed']
