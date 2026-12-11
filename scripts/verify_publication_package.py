"""Exercise immutable packages using a previously reviewed synthetic demo job.

Does not approve, reject, process, or publish any queued job.
"""
import json
from pathlib import Path
from verify_clean_deployment import command, http

ROOT = Path(__file__).resolve().parents[1]


def main():
    # This exact job is the known synthetic real-model intake recorded earlier;
    # never pick arbitrary business work from the queue.
    source = json.loads((ROOT/'reports/real-extraction-intake-first.json').read_text(encoding='utf-8'))
    job = source['job_id']
    tokens = json.loads(command('exec', '-T', 'api', 'python', '-c',
        "from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    status, detail = http('/admin/jobs/'+job, token=tokens['admin'])
    assert status == 200 and detail['state'] == 'approved'
    status, package = http('/governance/publication/'+job+'/package', {'as_of': '2026-11-15'}, tokens['admin'])
    assert status == 200
    path = '/governance/publication/packages/'+package['id']
    checks = {'approved_synthetic_snapshot_bound': package['payload']['approved_digest'] == detail['review_digest'],
              'real_catalogue_fingerprints_saved': bool(package['payload']['catalogue_fingerprints']),
              'projected_impact_and_conflicts_complete': package['payload']['complete'] and bool(package['payload']['proposed_impacts'])}
    status, fetched = http(path, token=tokens['admin'])
    checks['immutable_roundtrip_matches'] = status == 200 and fetched == package
    status, _ = http(path, token=tokens['compliance'])
    checks['narrow_role_cannot_read_admin_catalogue_snapshot'] = status == 403
    status, current = http('/admin/jobs/'+job, token=tokens['admin'])
    checks['package_creation_did_not_publish'] = status == 200 and current['state'] == 'approved'
    previous = ROOT/'reports/advanced-publication-package-live.json'
    if previous.exists():
        old = json.loads(previous.read_text(encoding='utf-8'))
        checks['same_package_after_container_recreation'] = old['package_id'] == package['id'] and old['created_at'] == package['created_at']
    report = {'passed': all(checks.values()), 'checks': checks, 'job_id': job,
              'package_id': package['id'], 'created_at': package['created_at'],
              'catalogue_count': len(package['payload']['catalogue_fingerprints']),
              'environment': 'live HTTP, real Neo4j; previously approved known synthetic source',
              'limitations': ['Package is not a publication authorization.',
                              'Two-person approval and transactional publication gate remain pending.']}
    previous.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True))
    assert report['passed']


if __name__ == '__main__':
    main()
