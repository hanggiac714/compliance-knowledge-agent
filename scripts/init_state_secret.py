"""Generate a project-local secret once; never display it."""
from pathlib import Path
import secrets
path=Path(__file__).resolve().parents[1]/'data/runtime/postgres-password.local'
path.parent.mkdir(parents=True,exist_ok=True)
try:
    with path.open('x',encoding='utf-8') as output:output.write(secrets.token_urlsafe(40))
except FileExistsError:pass
print('project_state_secret_ready')
