"""Offline one-way cutover after import verification; rollback needs reconciliation."""
import json
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.relational import connect
from compliance_agent.state_migration import current_manifest
from compliance_agent.settings import ROOT

with connect(None,'postgres') as conn:
    row=conn.execute('SELECT source_digest,manifest FROM state_import WHERE id=1').fetchone()
    if row is None or current_manifest(conn)!=json.loads(row['manifest']):
        raise SystemExit('verified_unchanged_import_required')
path=ROOT/'data/runtime/state-backend.json'
payload=json.dumps(dict(backend='postgres',source_digest=row['source_digest'],
                       sqlite_status='frozen_before_cutover_do_not_resume_without_reconciliation'))
temporary=path.with_suffix('.tmp')
with temporary.open('w',encoding='utf-8') as output:
    output.write(payload);output.flush();os.fsync(output.fileno())
os.replace(temporary,path)
print('verified_postgres_backend_selected')
