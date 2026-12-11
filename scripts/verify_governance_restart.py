"""Verify persisted synthetic governance decision after container recreation."""
import hashlib
import json
from pathlib import Path
from verify_clean_deployment import command, http

ROOT = Path(__file__).resolve().parents[1]


def main():
    baseline = json.loads((ROOT/'reports/advanced-governance-live.json').read_text(encoding='utf-8'))
    tokens = json.loads(command('exec', '-T', 'api', 'python', '-c',
        "from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    checks = {}
    path = '/governance/conflicts/'+baseline['case_id']+'?as_of=2026-11-15'
    status, result = http(path, token=tokens['compliance'])
    checks['decision_survived_container_recreation'] = status == 200 and result['state'] == 'needs_revision' and result['revision'] == 1
    checks['actor_and_reason_persisted'] = len(result['events']) == 1 and result['events'][0]['actor'] == 'clean-compliance' and bool(result['events'][0]['reason'])
    status, _ = http('/governance/conflicts/'+baseline['case_id']+'/decide?as_of=2026-11-15',
        {'expected_revision': 0, 'decision': 'compatible', 'reason': '重复提交应被拒绝并保留原裁决'}, tokens['compliance'])
    checks['duplicate_decision_rejected'] = status == 409
    status, _ = http(path, token=tokens['employee'])
    checks['employee_cannot_read_case'] = status == 403
    status, impact = http('/governance/impact', {'clause_id': 'CLAUSE-CONTRACT-001', 'as_of': '2026-11-15'}, tokens['compliance'])
    checks['impact_still_queryable'] = status == 200 and any(c['clause_id'] == 'CLAUSE-PAYMENT-001' for c in impact['impacts'])
    status, _ = http('/ready')
    checks['stack_ready'] = status == 200
    names = [*ROOT.joinpath('src').rglob('*.py'), ROOT/'app.py', ROOT/'compose.advanced.yml']
    hashes = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in names}
    fingerprint = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    output = {'passed': all(checks.values()), 'checks': checks, 'source_fingerprint': fingerprint,
              'scope': 'advanced batch A/B; persisted known synthetic decision; not final advanced release',
              'limitations': ['Does not test concurrent graph publication during a SQLite review commit.',
                              'Policy publication is not yet gated by governance decisions.']}
    (ROOT/'reports/advanced-governance-restart.json').write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(output, ensure_ascii=True))
    assert output['passed']


if __name__ == '__main__':
    main()
