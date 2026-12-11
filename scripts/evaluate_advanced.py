"""Freeze-aware governance scenarios; host-local or actual project Neo4j."""
import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.contracts import PolicyDataset
from compliance_agent.graph_store import ComplianceGraph
from compliance_agent.quality import evaluate_scenario
from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph
from compliance_agent.settings import neo4j_driver, neo4j_database

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--split',choices=['dev','holdout'],default='dev')
    parser.add_argument('--backend',choices=['local','neo4j'],default='local')
    args=parser.parse_args()
    directory=ROOT/'data/eval/advanced-v1'
    manifest=json.loads((directory/'manifest.json').read_text(encoding='utf-8'))
    for filename,expected in manifest['files'].items():
        assert hashlib.sha256((directory/filename).read_bytes()).hexdigest()==expected, 'frozen_data_changed'
    if args.split=='holdout':
        freeze=json.loads((ROOT/'reports/advanced-release-freeze.json').read_text(encoding='utf-8'))
        for filename,expected in freeze['source_files'].items():
            assert hashlib.sha256((ROOT/filename).read_bytes()).hexdigest()==expected, 'frozen_source_changed'
        # Exclusive marker precedes any evaluation; interrupted runs stay exposed.
        with (ROOT/'reports/advanced-holdout-first-exposure.json').open('x',encoding='utf-8') as handle:
            json.dump(dict(source_fingerprint=freeze['source_fingerprint'],backend=args.backend,
                           status='started_do_not_relabel_unseen'),handle)
    dataset=PolicyDataset.model_validate_json((directory/'dataset.json').read_text(encoding='utf-8'))
    cases=[json.loads(line) for line in (directory/(args.split+'.jsonl')).read_text(encoding='utf-8').splitlines()]
    rows=[]
    for case in cases:
        day=date.fromisoformat(case.get('as_of','2026-11-15')); role=case.get('role','compliance')
        graph=Neo4jReadOnlyGraph(neo4j_driver(),neo4j_database(),day,role) if args.backend=='neo4j' else ComplianceGraph(dataset,day,role)
        try: row=evaluate_scenario(graph,case)
        except Exception as error: row=dict(passed=False,category=case['kind'],root_cause=type(error).__name__)
        finally:
            if hasattr(graph,'close'): graph.close()
        rows.append(dict(id=case['id'],**row))
    report=dict(split=args.split,backend=args.backend,total=len(rows),passed=sum(r['passed'] for r in rows),
                rows=rows,label_origin=manifest['label_origin'],limitations=manifest['limitation'])
    destination=ROOT/'reports'/('advanced-eval-'+args.split+'-'+args.backend+'.json')
    destination.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))


if __name__=='__main__': main()
