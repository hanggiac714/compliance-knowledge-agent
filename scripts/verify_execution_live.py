"""Real provider + Neo4j accounting; no credentials or policy text in this report."""
import json
from pathlib import Path
from verify_clean_deployment import command, http

ROOT = Path(__file__).resolve().parents[1]


def main():
    status, body = http('/ask', {'question':'采购付款前需要哪些前置条件？'})
    trace = body.get('execution', {})
    checks = dict(real_answer=status == 200 and body.get('status') == 'answered',
                  execution_id=bool(trace.get('execution_id')),
                  real_model_count=trace.get('counts', {}).get('model_calls', 0) >= 1,
                  real_graph_count=trace.get('counts', {}).get('tool_calls', 0) >= 4,
                  measured_evidence=trace.get('counts', {}).get('evidence_bytes', 0) > 0,
                  node_durations=bool(trace.get('nodes')),
                  provider_usage=bool(trace.get('model_usage')),
                  unknown_price=trace.get('cost_status') == 'unknown_not_priced')
    raw = command('exec', '-T', 'api', 'python', '-c',
                  "import json; from pathlib import Path; print(Path('data/runtime/executions.jsonl').read_text().splitlines()[-1])")
    stored = json.loads(raw)
    checks['server_correlated_record'] = stored['execution_id'] == trace.get('execution_id')
    checks['no_question_in_trace'] = '采购付款' not in raw and all(k not in stored for k in ['question','answer','token','evidence'])
    report = dict(passed=all(checks.values()), checks=checks, execution=trace,
                  scope='known synthetic query; real provider and graph; not quality holdout')
    (ROOT/'reports/advanced-execution-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))
    assert report['passed']


if __name__ == '__main__': main()
