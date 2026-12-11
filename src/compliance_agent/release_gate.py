"""Local release evidence gate. Hashes code/data contracts, never project secrets."""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from .model_client import configured

RELEASE_FILES=['app.py','Dockerfile','compose.clean.yml','requirements-linux.lock.txt',
    'scripts/evaluate_suite.py','scripts/verify_model_integration.py','scripts/freeze_release.py',
    'data/policies/sample_policies.json','data/eval/midlevel-v1/manifest.json']


def model_identity():
    # Include provider/model choice in evidence binding, never the API key.
    return hashlib.sha256(json.dumps([os.getenv('COMPLIANCE_LLM_BASE_URL','').rstrip('/'),
        os.getenv('COMPLIANCE_LLM_MODEL','')],ensure_ascii=False).encode()).hexdigest()


def snapshot(root):
    root=Path(root)
    files={root/path for path in RELEASE_FILES}
    files.update((root/'src').rglob('*.py'))
    files.update((root/'data/entities').glob('*.json'))
    files.update((root/'data/policies/raw').glob('*.md'))
    if not all(path.is_file() for path in files):raise ValueError('release_file_missing')
    hashes={path.relative_to(root).as_posix():hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(files)}
    digest=hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest()
    return {'fingerprint':digest,'files':hashes}


def require_integrated_release(root):
    root=Path(root)
    if not configured():raise ValueError('project_model_configuration_required')
    current=snapshot(root)
    try:report=json.loads((root/'reports/model-integration.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):raise ValueError('real_model_integration_report_required') from None
    if report.get('status')!='passed' or report.get('real_model_called') is not True:
        raise ValueError('passed_real_model_integration_required')
    if report.get('release_fingerprint')!=current['fingerprint']:
        raise ValueError('real_model_integration_report_is_stale')
    if report.get('model_identity_fingerprint')!=model_identity():
        raise ValueError('model_provider_or_name_changed_since_integration')
    ledger=json.loads((root/'docs/acceptance-ledger.json').read_text(encoding='utf-8'))
    statuses={item['id']:item['status'] for item in ledger['items']}
    if any(statuses.get(identity)!='passed' for identity in ['03.02','06.02']):
        raise ValueError('real_model_acceptance_items_required')
    return current


def claim_holdout_run(root,current):
    path=Path(root)/'reports/holdout-run.json'
    record={'started_at':datetime.now(timezone.utc).isoformat(),'release_fingerprint':current['fingerprint'],
        'model_identity_fingerprint':model_identity(),
        'policy':'First exposure recorded; do not rerun or tune on this same holdout as unseen data.'}
    try:
        with path.open('x',encoding='utf-8') as output:json.dump(record,output,ensure_ascii=False,indent=2)
    except FileExistsError:raise ValueError('holdout_already_started_preserve_first_run') from None


def freeze(root):
    root=Path(root)
    current=require_integrated_release(root)
    path=root/'reports/release-freeze.json'
    record={'frozen_at':datetime.now(timezone.utc).isoformat(),**current,
        'scope':'code and synthetic corpus frozen before first holdout execution'}
    if path.exists():
        previous=json.loads(path.read_text(encoding='utf-8'))
        if previous.get('fingerprint')!=current['fingerprint']:
            raise ValueError('existing_release_freeze_differs_do_not_overwrite')
        return previous
    path.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    return record


def require_final_acceptance(root,backend,planner):
    if backend!='neo4j' or planner!='model':raise ValueError('final_requires_neo4j_and_model_planner')
    current=require_integrated_release(root)
    try:record=json.loads((Path(root)/'reports/release-freeze.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):raise ValueError('release_freeze_required') from None
    if record.get('fingerprint')!=current['fingerprint']:raise ValueError('release_changed_after_freeze')
    return current
