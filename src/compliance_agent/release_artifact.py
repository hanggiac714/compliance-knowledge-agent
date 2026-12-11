"""Immutable image metadata and safe runtime compatibility inspection."""
import hashlib
import json
from pathlib import Path
from .settings import ROOT


def source_state(root=ROOT):
    root=Path(root)
    paths=[p for folder in ['src','scripts'] for p in (root/folder).rglob('*') if p.is_file() and p.suffix in {'.py','.sql'}]
    paths += [root/p for p in ['app.py','requirements-linux.lock.txt','data/eval/career-release-v1/dev.json']]
    files={p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}
    return dict(fingerprint=hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest(),files=files)


def status():
    from .model_policy import ModelProfile
    from .model_planner import planning_mode
    from .knowledge_store import runtime_store
    from .relational import connect
    path=ROOT/'release.json'
    artifact=json.loads(path.read_text()) if path.is_file() else dict(release_id='development',schema_min=4,schema_max=4)
    with connect(None,'postgres') as conn:version=conn.execute('SELECT version FROM state_schema WHERE id=1').fetchone()[0]
    facts=runtime_store().status();source=source_state()
    model_id=ModelProfile.load().identity
    return dict(artifact=artifact,source_fingerprint=source['fingerprint'],source_matches=artifact.get('source_fingerprint')==source['fingerprint'],
        schema_version=version,schema_compatible=artifact['schema_min']<=version<=artifact['schema_max'],
        planner_mode=planning_mode(),model_config_id=model_id,model_config_compatible=model_id in artifact.get('supported_model_configs',[]),knowledge_revision=facts['revision'],
        snapshot_digest=facts['digest'],projection_ready=facts['projection_ready'])
