"""Offline seed from the existing graph; preserve nodes, approvals and receipts."""
import argparse
import json
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.contracts import Clause,PolicyDataset,PolicyVersion,SourceDocument
from compliance_agent.knowledge_store import KnowledgeStore,install_schema
from compliance_agent.knowledge_projection import process_projection,assert_marker
from compliance_agent.relational import connect
from compliance_agent.settings import ROOT,neo4j_driver,neo4j_database

parser=argparse.ArgumentParser();parser.add_argument('--offline-confirmed',action='store_true',required=True)
parser.add_argument('--activate',action='store_true');args=parser.parse_args()
store=KnowledgeStore(None,backend='postgres')
if args.activate:
    current=store.current();driver=neo4j_driver()
    try:assert_marker(driver,neo4j_database(),current)
    finally:driver.close()
    marker=ROOT/'data/runtime/state-backend.json';data=json.loads(marker.read_text())
    if data['backend']!='postgres':raise SystemExit('postgres_cutover_required')
    data['knowledge_mode']='managed';data['knowledge_initial_digest']=current['digest']
    temporary=marker.with_suffix('.tmp')
    with temporary.open('w',encoding='utf-8') as output:
        output.write(json.dumps(data));output.flush();os.fsync(output.fileno())
    os.replace(temporary,marker)
    print('managed_knowledge_mode_selected')
else:
    install_schema();driver=neo4j_driver()
    try:
        with driver.session(database=neo4j_database(),default_access_mode='READ') as session:
            clauses=[Clause.model_validate_json(row['data']) for row in session.run('MATCH (c:Clause) RETURN c.data_json AS data LIMIT 1001')]
            documents=[SourceDocument.model_validate(dict(row['data'])) for row in session.run('MATCH (d:SourceDocument) RETURN properties(d) AS data LIMIT 1001')]
            versions=[PolicyVersion.model_validate(dict(row['data'])) for row in session.run('MATCH (v:PolicyVersion) RETURN properties(v) AS data LIMIT 1001')]
        if len(clauses)>500 or len(documents)>1000 or len(versions)>1000:raise ValueError('bootstrap_snapshot_budget_exceeded')
        dataset=PolicyDataset(documents=documents,versions=versions,clauses=clauses)
        revision=store.bootstrap(dataset)
        result=process_projection(store,driver,neo4j_database())
        assert_marker(driver,neo4j_database(),store.current())
        report=dict(passed=True,revision=revision,digest=store.current()['digest'],clauses=len(clauses),documents=len(documents),versions=len(versions),
            projection=result,scope='Offline existing-graph migration; legacy facts are archived as existing, not newly extracted or independently relabelled')
        (ROOT/'reports/career-knowledge-bootstrap.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(json.dumps(report))
    finally:driver.close()
