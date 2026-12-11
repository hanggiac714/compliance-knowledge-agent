"""Real HTTP/Neo4j + real extraction of known synthetic review-only examples.

Creates two synthetic rules with differing approvers, publishes only those known
examples through review endpoints, and leaves the resulting conflict pending for
the browser/manual review demonstration. Never processes unrelated queued work.
"""
import json
from pathlib import Path
import uuid
from verify_clean_deployment import command, http

ROOT = Path(__file__).resolve().parents[1]


def main():
    tokens = json.loads(command('exec', '-T', 'api', 'python', '-c',
        "from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    checks = {}
    status, jobs = http('/admin/jobs', token=tokens['admin'])
    if status != 200 or any(item['state'] == 'queued' for item in jobs['jobs']):
        raise SystemExit('Unrelated queued work exists or management unavailable.')
    identity = uuid.uuid4().hex[:8]
    matter = '合成治理核对'+identity
    text = '# 合成治理差异示例\n\n## 部门审核条款\n\n'+matter+'由部门负责人审批。\n\n## 财务审核条款\n\n'+matter+'由财务负责人审批。\n'
    status, registered = http('/admin/intake', {'text': text, 'policy_id': 'POL-GOV-'+identity,
        'version_id': 'VER-GOV-'+identity, 'effective_from': '2026-01-01', 'matter': matter}, tokens['admin'])
    assert status == 200 and len(registered['jobs']) == 2
    candidates = []
    for job in registered['jobs']:
        status, _ = http('/admin/process?limit=1', {}, tokens['admin'])
        assert status == 200
        status, detail = http('/admin/jobs/'+job, token=tokens['compliance'])
        assert status == 200 and detail['state'] == 'pending_review'
        candidate = detail['result']['candidate']
        expected = '部门负责人' if '部门审核' in candidate['title'] else '财务负责人'
        assert candidate['approval_roles'] == [expected]
        assert candidate['applies_to'] == [matter] and expected in candidate['text']
        candidates.append(candidate)
        status, _ = http('/admin/jobs/'+job+'/approve', {'clause': candidate}, tokens['compliance'])
        assert status == 200
        status, _ = http('/admin/jobs/'+job+'/publish', {}, tokens['admin'])
        assert status == 200
    checks['real_model_known_synthetic_candidates_reviewed_and_published'] = True
    status, impact = http('/governance/impact', {'clause_id': 'CLAUSE-CONTRACT-001', 'as_of': '2026-11-15'}, tokens['compliance'])
    checks['real_graph_reverse_contract_payment_impact'] = status == 200 and any(
        c['clause_id'] == 'CLAUSE-PAYMENT-001' and c['distance'] == 1 for c in impact['impacts'])
    status, _ = http('/governance/impact', {'clause_id': 'CLAUSE-CONTRACT-001', 'as_of': '2026-11-15'}, tokens['employee'])
    checks['employee_governance_access_denied'] = status == 403
    status, report = http('/governance/conflicts/scan', {'as_of': '2026-11-15'}, tokens['compliance'])
    assert status == 200
    selected = [c for c in report['candidates'] if matter in c['shared_matters']]
    assert len(selected) == 1
    case = selected[0]
    checks['real_graph_paired_evidence_candidate'] = len(case['sides']) == 2 and case['interpretation'] == 'candidate_requires_human_review'
    status, repeated = http('/governance/conflicts/scan', {'as_of': '2026-11-15'}, tokens['compliance'])
    checks['repeat_scan_deduplicates_same_case'] = status == 200 and case['id'] in repeated['registered_case_ids']
    status, detail = http('/governance/conflicts/'+case['id']+'?as_of=2026-11-15', token=tokens['compliance'])
    checks['candidate_left_for_human_review'] = status == 200 and detail['state'] == 'pending_review' and detail['revision'] == 0
    result = {'passed': all(checks.values()), 'checks': checks, 'matter': matter, 'case_id': case['id'],
              'clause_ids': [c['id'] for c in candidates], 'impact': impact,
              'candidate_kind': case['kind'], 'environment': 'live HTTP API, real independent Neo4j, real project chat model',
              'review_scope': 'scripted review of known synthetic facts only; not independent human review quality',
              'limitations': ['Approval differences are human-review candidates, not proven legal contradictions.',
                              'Governance decisions do not yet block publication or alter question answering.']}
    path = ROOT/'reports/advanced-governance-live.json'
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'passed': result['passed'], 'checks': checks, 'case_id': case['id']}))
    assert result['passed']


if __name__ == '__main__':
    main()
