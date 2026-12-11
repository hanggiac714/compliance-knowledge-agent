"""Default: development only. Holdout requires an explicit final-acceptance flag."""
import argparse
import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.eval_suite import load_rows, sha256_file, evaluate_suite
from compliance_agent.graph_store import load_default_graph
from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph
from compliance_agent.settings import neo4j_driver, neo4j_database
from compliance_agent.release_gate import require_final_acceptance,snapshot,claim_holdout_run

ROOT=Path(__file__).resolve().parents[1]


class ReleasedNeo4jGraph(Neo4jReadOnlyGraph):
    def __init__(self,*args,release_ids,**kwargs):
        super().__init__(*args,**kwargs)
        self.release_ids=set(release_ids)

    def active_clauses(self):
        return [c for c in super().active_clauses() if c.id in self.release_ids]

    def clauses_for_matter(self,matter):
        return [c for c in super().clauses_for_matter(matter) if c.id in self.release_ids]

    def dependency_clauses(self,clause_ids):
        ids=[identity for identity in clause_ids if identity in self.release_ids]
        return [c for c in super().dependency_clauses(ids) if c.id in self.release_ids]


class FaultGraph:
    def __init__(self, fault): self.fault=fault
    def active_clauses(self):
        if self.fault=='timeout': raise TimeoutError('injected acceptance fault')
        if self.fault=='database_unavailable': raise ConnectionError('injected acceptance fault')
        raise ValueError('injected acceptance fault')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--backend',choices=['local','neo4j'],default='local')
    parser.add_argument('--planner',choices=['lexical','model'],default='lexical')
    parser.add_argument('--semantic',choices=['off','local'],default='off')
    parser.add_argument('--final-acceptance',action='store_true')
    args=parser.parse_args()
    os.environ['COMPLIANCE_PLANNER_MODE']=args.planner
    os.environ['COMPLIANCE_SEMANTIC_BACKEND']=args.semantic
    if args.final_acceptance:
        try:
            frozen=require_final_acceptance(ROOT,args.backend,args.planner)
            if (ROOT/'reports/holdout-run.json').exists():raise ValueError('holdout_already_started_preserve_first_run')
        except ValueError as error:raise SystemExit(str(error)) from None
    release_ids={c.id for c in load_default_graph().dataset.clauses}
    folder=ROOT/'data/eval/midlevel-v1'
    manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    splits=['dev','holdout'] if args.final_acceptance else ['dev']
    for name in [split+'.jsonl' for split in splits]:
        entry=manifest['files'][name]
        if sha256_file(folder/name)!=entry['sha256']:raise SystemExit('Frozen evaluation file changed: '+name)
    def factory(row):
        if row.get('fault'):return FaultGraph(row['fault'])
        if args.backend=='neo4j':return ReleasedNeo4jGraph(neo4j_driver(),neo4j_database(),date.fromisoformat(row['as_of']),row['role'],release_ids=release_ids)
        graph=load_default_graph()
        graph.as_of=date.fromisoformat(row['as_of']); graph.role=row['role']
        return graph
    for split in splits:
        if split=='holdout':claim_holdout_run(ROOT,frozen)
        rows=load_rows(folder/(split+'.jsonl'))
        report={'created_at':datetime.now(timezone.utc).isoformat(),'backend':args.backend,
            'planner':args.planner,'semantic_backend':args.semantic,
            'final_acceptance':args.final_acceptance,'release_fingerprint':snapshot(ROOT)['fingerprint'],
            'split':split,'dataset_hash':manifest['files'][split+'.jsonl']['sha256'],
            'corpus_clause_ids':sorted(release_ids),
            'corpus_sha256':sha256_file(ROOT/'data/policies/sample_policies.json'),
            'limitations':['Synthetic developer labels; small correlated corpus.',
                'BM25 baseline returns quotations only; graph facts and abstention are additional capabilities.',
                'Latency is sequential local measurement, not production throughput.',
                'Fault rows are injected transport faults, not real service outages.'],
            'systems':[evaluate_suite(rows,factory,system) for system in ['graph','bm25']]}
        suffix='' if args.planner=='lexical' and args.semantic=='off' else '-'+args.planner+'-'+args.semantic
        path=ROOT/f'reports/eval-{split}-{args.backend}{suffix}.json'
        path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({'report':str(path),'summaries':{s['system']:s['summary'] for s in report['systems']}},ensure_ascii=True))

if __name__=='__main__':main()
