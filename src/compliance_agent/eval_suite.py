"""Label-based evaluation and a retrieval-only BM25 comparison."""
from __future__ import annotations
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
from time import perf_counter
from .qa_engine import QAResult


def load_rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def character_terms(text):
    text = ''.join(c.lower() for c in text if c.isalnum())
    return Counter(text[i:i+2] for i in range(max(0, len(text)-1)))


class DocumentRetrievalBaseline:
    """Original paragraph BM25, same date/role filter, no planner or graph facts.

    Chinese bigrams need no downloaded model. This is retrieval, not generative RAG.
    """
    def __init__(self, graph, top_k=2):
        self.graph, self.top_k = graph, top_k

    def answer(self, question):
        clauses = self.graph.active_clauses()
        terms = [character_terms(c.title + c.text) for c in clauses]
        query = character_terms(question)
        average = sum(sum(t.values()) for t in terms) / max(len(terms), 1)
        ranked = []
        for clause, counts in zip(clauses, terms):
            score = 0.0
            for word in query:
                frequency = counts[word]
                df = sum(word in t for t in terms)
                idf = math.log(1 + (len(terms)-df+.5)/(df+.5))
                score += idf * frequency * 2.2 / (frequency + 1.2*(.25+.75*sum(counts.values())/max(average, 1)))
            if score > 0: ranked.append((score, clause))
        ranked.sort(key=lambda pair: (-pair[0], pair[1].id))
        evidence = [self.graph.evidence_for_clause(c) for _, c in ranked[:self.top_k]]
        return QAResult('answered' if evidence else 'no_answer', 'retrieval',
                        '\n'.join(e.text for e in evidence), evidence)


def score_result(row, result, latency_ms, graph, error_type=None):
    expected = set(row['expected_clause_ids'])
    found = {e.clause_id for e in result.evidence}
    tp = len(expected & found)
    precision = tp / len(found) if found else float(not expected)
    recall = tp / len(expected) if expected else float(not found)
    visible = {c.id: c for c in graph.active_clauses()} if not row.get('fault') else {}
    misquotes = []
    for e in result.evidence:
        clause = visible.get(e.clause_id)
        if clause is None or graph.evidence_for_clause(clause) != e: misquotes.append(e.clause_id)
    facts = {f['clause_id']: f for f in result.facts}
    checks = {}
    for clause_id, fields in row.get('expected_facts', {}).items():
        for name, value in fields.items():
            checks[clause_id + '.' + name] = facts.get(clause_id, {}).get(name) == value
    text = result.answer + '\n' + '\n'.join(result.limitations)
    for fragment in row.get('required_text', []): checks['contains:' + fragment] = fragment in text
    exceptions={e['rule_id']:e['status'] for e in result.exception_evaluations}
    for rule_id,status in row.get('expected_exception_statuses',{}).items():
        checks['exception:'+rule_id]=exceptions.get(rule_id)==status
    forbidden = [s for s in row.get('forbidden_text', []) if s in text]
    state_ok = result.status == row['expected_status']
    causes = []
    if error_type: causes.append('runtime_error')
    if not state_ok: causes.append('decision_state')
    if found - expected: causes.append('extra_citation')
    if expected - found: causes.append('missing_citation')
    if misquotes: causes.append('invalid_or_invisible_source')
    if checks and not all(checks.values()): causes.append('business_fact_or_exception')
    if forbidden: causes.append('forbidden_claim')
    return {
        'id': row['id'], 'category': row['category'], 'question': row['question'],
        'role': row['role'], 'as_of': row['as_of'], 'fault': row.get('fault'),
        'expected_status': row['expected_status'], 'actual_status': result.status,
        'expected_clause_ids': sorted(expected), 'actual_clause_ids': sorted(found),
        'status_correct': state_ok, 'citation_precision': precision, 'citation_recall': recall,
        'citation_exact': expected == found, 'misquoted_clause_ids': misquotes,
        'fact_checks': checks, 'forbidden_claims': forbidden,
        'latency_ms': round(latency_ms, 3), 'error_type': error_type,
        'root_causes': causes, 'passed': not causes,
    }


def summarize(rows):
    total = len(rows)
    fact_values = [value for row in rows for value in row['fact_checks'].values()]
    latencies = sorted(r['latency_ms'] for r in rows)
    categories = {}
    for row in rows:
        stat = categories.setdefault(row['category'], {'total': 0, 'passed': 0})
        stat['total'] += 1
        stat['passed'] += row['passed']
    answerable = [r for r in rows if r['expected_status']=='answered' and not r['fault']]
    return {
        'total': total, 'passed': sum(r['passed'] for r in rows),
        'strict_pass_rate': sum(r['passed'] for r in rows)/max(total, 1),
        'status_accuracy': sum(r['status_correct'] for r in rows)/max(total, 1),
        'citation_precision_macro': sum(r['citation_precision'] for r in rows)/max(total, 1),
        'citation_recall_macro': sum(r['citation_recall'] for r in rows)/max(total, 1),
        'citation_exact_rate': sum(r['citation_exact'] for r in rows)/max(total, 1),
        'misquoted_citations': sum(len(r['misquoted_clause_ids']) for r in rows),
        'fact_checks': len(fact_values),
        'fact_accuracy': sum(fact_values)/len(fact_values) if fact_values else None,
        'latency_p50_ms': latencies[(total-1)//2] if total else None,
        'latency_p95_ms': latencies[min(total-1, math.ceil(total*.95)-1)] if total else None,
        'root_causes': dict(Counter(c for r in rows for c in r['root_causes'])),
        'by_category': categories,
        'shared_retrieval_metrics': {
            'scope':'answerable rows only; comparable between quotation retrieval and graph',
            'total':len(answerable),
            'citation_precision_macro':sum(r['citation_precision'] for r in answerable)/max(len(answerable),1),
            'citation_recall_macro':sum(r['citation_recall'] for r in answerable)/max(len(answerable),1),
            'citation_exact_rate':sum(r['citation_exact'] for r in answerable)/max(len(answerable),1),
        },
    }


def evaluate_suite(rows, graph_factory, system='graph'):
    from .orchestrator import ComplianceOrchestrator
    from .qa_engine import ComplianceQA
    output = []
    for row in rows:
        graph = graph_factory(row)
        runner = ComplianceOrchestrator(ComplianceQA(graph)) if system == 'graph' else DocumentRetrievalBaseline(graph)
        error = None
        trace=None
        start = perf_counter()
        try:
            if system=='graph':
                from .contracts import BusinessContext
                state=runner.run(row['question'],BusinessContext.model_validate(row['context']) if 'context' in row else None)
                result=state.result
                trace={'events':state.events,'retries':state.retries,'human_handoff':state.human_handoff,
                    'handled_error_type':state.error_type,'query_plan':result.plan if result else {}}
            else:result=runner.answer(row['question'])
            if result is None: raise ValueError('missing_result')
        except Exception as exc:
            error = type(exc).__name__
            result = QAResult('error', 'runtime', '')
        elapsed = (perf_counter()-start)*1000
        try:
            scored=score_result(row, result, elapsed, graph, error)
            if trace is not None:scored['execution_trace']=trace
            output.append(scored)
        finally:
            if hasattr(graph, 'close'): graph.close()
    return {'system': system, 'summary': summarize(output), 'rows': output}
