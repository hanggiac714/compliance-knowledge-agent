"""After real cutover: fail closed, preserve source and refuse stale reimport."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.settings import ROOT
from compliance_agent.relational import connect,runtime_backend
from compliance_agent.state_migration import snapshot_sources,current_manifest,import_sqlite

paths={name:ROOT/'data/runtime'/(name+'.sqlite3') for name in ['sessions','ingestion','governance']}
folder=ROOT/'data/runtime/migration-snapshots'/('guard-'+datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f'))
baseline=json.loads((ROOT/'reports/career-state-migration.json').read_text())
_,source=snapshot_sources(paths,folder)
checks=dict(original_sqlite_logically_unchanged=source==baseline['tables'])
with connect(None,'postgres') as conn:before=current_manifest(conn)
try:import_sqlite(paths,folder.with_name(folder.name+'-retry'))
except ValueError as error:checks['changed_target_reimport_refused']=str(error)=='target_changed_or_source_differs_no_overwrite'
else:checks['changed_target_reimport_refused']=False
with connect(None,'postgres') as conn:checks['refused_import_did_not_change_pg']=current_manifest(conn)==before
os.environ['COMPLIANCE_RELATIONAL_BACKEND']='sqlite'
try:runtime_backend()
except RuntimeError:checks['sqlite_runtime_rejected_after_cutover']=True
else:checks['sqlite_runtime_rejected_after_cutover']=False
os.environ['COMPLIANCE_RELATIONAL_BACKEND']='postgres'
checks['postgres_runtime_selected']=runtime_backend()=='postgres'
report=dict(passed=all(checks.values()),checks=checks,scope='actual main project PostgreSQL cutover, original SQLite snapshot comparison; no backend fallback')
(ROOT/'reports/career-state-guards.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print(json.dumps(report));assert report['passed']
