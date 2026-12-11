"""Seed exactly 100 known synthetic clauses in the isolated capacity stack."""
import hashlib
import json
from pathlib import Path
import secrets
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.relational import connect,begin_write
from compliance_agent.settings import ROOT,neo4j_driver,neo4j_database
from compliance_agent.contracts import PolicyDataset,SourceDocument,PolicyVersion,Clause,SourceLocation
from compliance_agent.knowledge_store import install_schema,KnowledgeStore
from compliance_agent.model_circuit import install_schema as install_model
from compliance_agent.observability import install_schema as install_trace
from compliance_agent.knowledge_projection import process_projection

with connect(None,'postgres') as conn:
    begin_write(conn)
    if not conn.execute("SELECT to_regclass('public.state_schema') IS NOT NULL").fetchone()[0]:
        for statement in (ROOT/'src/compliance_agent/migrations/001_state.sql').read_text().split(';'):
            if statement.strip():conn.execute(statement)
with connect(None,'postgres') as conn:version=conn.execute('SELECT version FROM state_schema WHERE id=1').fetchone()[0]
if version==1:install_schema()
if version<=2:install_model()
install_trace()
lines=[f'容量事项{i:03d}需要材料{i:03d}。' for i in range(100)]
source=ROOT/'data/policies/archive/capacity-source.md';source.parent.mkdir(parents=True,exist_ok=True);source.write_text('\n'.join(lines),encoding='utf-8')
dataset=PolicyDataset(documents=[SourceDocument(id='DOC-CAPACITY',name='known-synthetic-capacity',uri=source.relative_to(ROOT).as_posix(),sha256=hashlib.sha256(source.read_bytes()).hexdigest(),synthetic=True)],
    versions=[PolicyVersion(id='VER-CAPACITY',policy_id='POL-CAPACITY',status='active',effective_from='2026-01-01')],
    clauses=[Clause(id=f'CLAUSE-CAP-{i:03d}',title=f'合成条款{i:03d}',text=lines[i],source_id='DOC-CAPACITY',version_id='VER-CAPACITY',
        location=SourceLocation(line_start=i+1,line_end=i+1),applies_to=[f'容量事项{i:03d}'],required_materials=[f'材料{i:03d}'],
        allowed_roles=['compliance'] if i==99 else ['employee','compliance']) for i in range(100)])
store=KnowledgeStore(None,backend='postgres');store.bootstrap(dataset,'capacity-seed')
driver=neo4j_driver()
try:result=process_projection(store,driver,neo4j_database())
finally:driver.close()
folder=ROOT/'data/runtime';folder.mkdir(parents=True,exist_ok=True)
tokens={role:secrets.token_urlsafe(32) for role in ['employee','compliance','admin']}
identities={hashlib.sha256(token.encode()).hexdigest():dict(subject='capacity-'+role,role=role) for role,token in tokens.items()}
tokens['admin_two']=secrets.token_urlsafe(32)
identities[hashlib.sha256(tokens['admin_two'].encode()).hexdigest()]=dict(subject='capacity-admin-two',role='admin')
(folder/'access-tokens.local.json').write_text(json.dumps(tokens))
(folder/'identities.json').write_text(json.dumps(identities))
(folder/'state-backend.json').write_text(json.dumps(dict(backend='postgres',knowledge_mode='managed',scope='isolated-capacity-only')))
print(json.dumps(dict(passed=store.status()['projection_ready'],clauses=100,employee_visible=99,projection=result)))
