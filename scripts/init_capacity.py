"""Independent local credentials and copied primary subset, never displayed."""
import json
from pathlib import Path
import secrets
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.settings import ROOT,load_project_env
import os
folder=ROOT/'data/runtime/capacity';folder.mkdir(parents=True,exist_ok=True)
manifest=folder/'environment.json'
if not manifest.exists():
    project='compliance-capacity-'+secrets.token_hex(4)
    manifest.write_text(json.dumps(dict(project=project,owner_scope='career-capacity-v1')),encoding='utf-8')
record=json.loads(manifest.read_text())
if record['owner_scope']!='career-capacity-v1' or not record['project'].startswith('compliance-capacity-'):raise SystemExit('capacity_scope_mismatch')
env=folder/'local.env'
if not env.exists():
    password=secrets.token_urlsafe(36)
    env.write_text('CAPACITY_PROJECT='+record['project']+'\nCAPACITY_NEO4J_PASSWORD='+secrets.token_urlsafe(36)+'\n',encoding='utf-8')
    (folder/'pg-password.local').write_text(password,encoding='utf-8')
load_project_env()
primary={key:os.getenv(key,'') for key in ['COMPLIANCE_LLM_BASE_URL','COMPLIANCE_LLM_API_KEY','COMPLIANCE_LLM_MODEL','COMPLIANCE_LLM_CONFIG_REVISION']}
primary['COMPLIANCE_LLM_CONFIG_REVISION']=primary['COMPLIANCE_LLM_CONFIG_REVISION'] or 'local-primary-v1'
if not all(primary[key] for key in ['COMPLIANCE_LLM_BASE_URL','COMPLIANCE_LLM_API_KEY','COMPLIANCE_LLM_MODEL']):raise SystemExit('project_primary_model_required')
(folder/'primary.local.json').write_text(json.dumps(primary),encoding='utf-8')
print('capacity_local_environment_ready')
