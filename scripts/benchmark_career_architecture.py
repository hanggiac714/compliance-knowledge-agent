"""Measure source coverage and cost boundaries; never equate retrieval with QA."""
from datetime import date
import json
from pathlib import Path
import statistics
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.settings import neo4j_driver,neo4j_database
from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph
from compliance_agent.contracts import PolicyDataset,BusinessContext
from compliance_agent.applicability import scope_decision
from compliance_agent.document_retrieval import rank_passages,conditioned_passages
from compliance_agent.entity_linker import EntityLinker

ROOT=Path(__file__).resolve().parents[1]


def summary(values):
    values=sorted(values)
    return dict(count=len(values),median_ms=statistics.median(values) if values else None,
                p95_ms=values[min(len(values)-1,int(.95*len(values)))] if values else None)


def main():
    output=ROOT/'reports/career-architecture-benchmark.json'
    if output.exists():raise RuntimeError('benchmark_exists_preserve_measurement')
    dataset=PolicyDataset.model_validate_json((ROOT/'data/eval/career-v1/reviewed-dataset.json').read_text(encoding='utf-8'))
    tasks=[json.loads(line) for line in (ROOT/'data/eval/career-v1/dev.jsonl').read_text(encoding='utf-8').splitlines()]
    graph_run=json.loads((ROOT/'reports/career-dev-model-initial.json').read_text(encoding='utf-8'))
    assert graph_run['processed']==80 and len(graph_run['rows'])==80
    allowed={c.id for c in dataset.clauses};rows=[]
    for task in tasks:
        original=next(row for row in graph_run['rows'] if row['id']==task['id'])
        if task['kind'] in {'impact','conflict'}:
            rows.append(dict(id=task['id'],text_route_supported=False,reason='requires_graph_governance_operation',graph_passed=original['passed']))
            continue
        graph=Neo4jReadOnlyGraph(neo4j_driver(),neo4j_database(),date.fromisoformat(task['as_of']),task['role'])
        started=time.perf_counter()
        try:clauses=[c for c in graph.active_clauses() if c.id in allowed]
        finally:graph.close()
        read_ms=(time.perf_counter()-started)*1000
        context=BusinessContext(department=task['department'],business_role=task['business_role'])
        started=time.perf_counter();plain=rank_passages(task['question'],clauses);plain_ms=(time.perf_counter()-started)*1000
        started=time.perf_counter();hybrid=conditioned_passages(task['question'],clauses,context);hybrid_ms=(time.perf_counter()-started)*1000
        wanted=set(original.get('expected',[]));found_plain={p['clause_id'] for p in plain};found_hybrid={p['clause_id'] for p in hybrid['passages']}
        byid={c.id:c for c in clauses};amount=EntityLinker.amount(task['question'])
        def unsatisfied(items):
            invalid=[]
            for item in items:
                clause=byid[item['clause_id']];status,required=scope_decision(clause,context)
                if status!='applicable' or required or (amount and clause.amount_condition and not clause.amount_condition.overlaps(amount)):
                    invalid.append(clause.id)
            return invalid
        rows.append(dict(id=task['id'],text_route_supported=True,question_kind=task['kind'],expected_sources=sorted(wanted),
             graph_passed=original['passed'],graph_duration_ms=original['duration_ms'],graph_execution=original['execution'],
             snapshot_read_ms=round(read_ms,3),visible_clause_count=len(clauses),
             plain=dict(ids=sorted(found_plain),rank_ms=round(plain_ms,3),source_recall=len(wanted&found_plain)/len(wanted) if wanted else None,
                        unsatisfied_candidate_ids=unsatisfied(plain)),
             conditioned=dict(ids=sorted(found_hybrid),rank_ms=round(hybrid_ms,3),source_recall=len(wanted&found_hybrid)/len(wanted) if wanted else None,
                        unsatisfied_candidate_ids=unsatisfied(hybrid['passages']),dependency_count=len(hybrid['dependencies']),missing_context=hybrid['missing_context'])))
    supported=[r for r in rows if r['text_route_supported']]
    positive=[r for r in supported if r['expected_sources']]
    data=dict(graph_task_passed=graph_run['passed'],graph_task_total=80,text_supported_tasks=len(supported),
        graph_total_model_calls=sum(row['execution']['counts']['model_calls'] for row in graph_run['rows']),
        graph_total_reported_tokens=sum(u.get('total_tokens',0) for row in graph_run['rows'] for u in row['execution']['model_usage']),
        graph_latency=summary([r['duration_ms'] for r in graph_run['rows']]),snapshot_read=summary([r['snapshot_read_ms'] for r in supported]),
        plain_rank=summary([r['plain']['rank_ms'] for r in supported]),conditioned_rank=summary([r['conditioned']['rank_ms'] for r in supported]),
        plain_positive_source_recall=sum(r['plain']['source_recall'] for r in positive)/len(positive),
        conditioned_positive_source_recall=sum(r['conditioned']['source_recall'] for r in positive)/len(positive),
        plain_unsatisfied_candidates=sum(len(r['plain']['unsatisfied_candidate_ids']) for r in supported),
        conditioned_unsatisfied_candidates=sum(len(r['conditioned']['unsatisfied_candidate_ids']) for r in supported),
        retrieval_model_calls=0,retrieval_output='candidate passages only; no generated answer or task pass-rate',cost_status='unknown_not_priced')
    report=dict(summary=data,rows=rows,dataset='same 80 development tasks, actual role/date-visible Neo4j snapshot',
                environment='local sequential retrieval measurements; graph latency/token numbers from the recorded real-model run',
                limitations=['No claim that passage recall equals task accuracy.',
                    'Lexical passages use reviewed clause text as document corpus; not a Milvus or neural-RAG benchmark.',
                    'Rank timing excludes shared database read; no concurrent SLA.',
                    'Conditional route uses reviewed metadata; metadata extraction quality remains a separate dependency.'])
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(data))


if __name__=='__main__':main()
