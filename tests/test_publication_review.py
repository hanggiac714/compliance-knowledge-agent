from datetime import date
import json
import sqlite3
import pytest
from compliance_agent.contracts import Clause, PolicyDataset, SourceDocument, PolicyVersion
from compliance_agent.ingestion import sha
from compliance_agent.graph_store import ComplianceGraph
from compliance_agent.publication_review import build_review_package, ReviewPackageStore


@pytest.fixture
def proposal(monkeypatch):
    import compliance_agent.publication_review as module
    monkeypatch.setattr(module, 'validate_provenance', lambda dataset, root: [])
    def clause(identity, approver, dependencies=()):
        return Clause(id=identity, version_id='V', source_id='D', title=identity,
                      text=approver+'审批', applies_to=['测试申请'], approval_roles=[approver],
                      approval_steps=[{'order': 1, 'role': approver}], dependencies=list(dependencies))
    docs = [SourceDocument(id='D', name='合成资料', uri='synthetic.md')]
    versions = [PolicyVersion(id='V', policy_id='P', effective_from=date(2026, 1, 1), status='active')]
    dataset = PolicyDataset(documents=docs, versions=versions, clauses=[clause('A', '经理')])
    graph = ComplianceGraph(PolicyDataset(documents=docs, versions=versions,
        clauses=[clause('B', '总监', ['A'])]), as_of=date(2026, 11, 15), role='admin')
    approved = dataset.model_dump(mode='json')
    item = {'id': 'job', 'state': 'approved', 'reviewer': 'human', 'approved': approved,
            'review_digest': sha(approved)}
    return item, graph


def test_package_binds_proposal_catalogue_impacts_and_paired_evidence(proposal, tmp_path):
    item, graph = proposal
    package = build_review_package(item, graph, tmp_path, graph.as_of, 'creator')
    payload = package['payload']
    assert payload['complete'] and payload['approved_digest'] == item['review_digest']
    assert payload['proposed_impacts'][0]['impacts'][0]['clause_id'] == 'B'
    assert len(payload['conflicts']['candidates']) == 1
    assert {s['clause']['id'] for s in payload['conflicts']['candidates'][0]['sides']} == {'A', 'B'}
    assert graph.active_clauses()[0].id == 'B'  # no source graph mutation
    store = ReviewPackageStore(tmp_path/'packages.sqlite3')
    first = store.put(package)
    assert store.put(package | {'created_by': 'second'})['created_by'] == 'creator'
    assert ReviewPackageStore(store.path).verify(first['id'], item, graph, tmp_path) == first


def test_package_rejects_changed_graph_proposal_date_or_archive(proposal, tmp_path, monkeypatch):
    item, graph = proposal
    store = ReviewPackageStore(tmp_path/'packages.sqlite3')
    package = store.put(build_review_package(item, graph, tmp_path, graph.as_of, 'admin'))
    graph.dataset.clauses[0].text = '修改过的下游原文'
    with pytest.raises(ValueError, match='catalogue_changed'):
        store.verify(package['id'], item, graph, tmp_path)
    item['approved']['clauses'][0]['text'] = '被修改的提案'
    with pytest.raises(ValueError, match='snapshot_modified'):
        store.verify(package['id'], item, graph, tmp_path)
    monkeypatch.setattr('compliance_agent.publication_review.validate_provenance', lambda d, r: ['changed'])
    with pytest.raises(ValueError):
        build_review_package(item, graph, tmp_path, graph.as_of, 'admin')


def test_package_integrity_and_effective_date_checks(proposal, tmp_path):
    item, graph = proposal
    with pytest.raises(ValueError, match='not_effective'):
        build_review_package(item, graph, tmp_path, date(2025, 1, 1), 'admin')
    store = ReviewPackageStore(tmp_path/'packages.sqlite3')
    package = store.put(build_review_package(item, graph, tmp_path, graph.as_of, 'admin'))
    with pytest.raises(ValueError, match='proposal_changed'):
        store.verify(package['id'], item | {'reviewer': 'other-reviewer'}, graph, tmp_path)
    graph.as_of = date(2026, 11, 16)
    with pytest.raises(ValueError, match='date_changed'):
        store.verify(package['id'], item, graph, tmp_path)
    with sqlite3.connect(store.path) as conn:
        altered = package['payload'] | {'complete': False}
        conn.execute('UPDATE publication_packages SET payload=? WHERE id=?', (json.dumps(altered), package['id']))
    with pytest.raises(ValueError, match='integrity'):
        store.get(package['id'])


def test_package_refuses_missing_dependency_and_nonapproved_job(proposal, tmp_path):
    item, graph = proposal
    with pytest.raises(ValueError, match='approved_unpublished'):
        build_review_package(item | {'state': 'pending_review'}, graph, tmp_path, graph.as_of, 'admin')
    item['approved']['clauses'][0]['dependencies'] = ['ABSENT']
    item['review_digest'] = sha(item['approved'])
    with pytest.raises(ValueError, match='dependency_not_effective'):
        build_review_package(item, graph, tmp_path, graph.as_of, 'admin')


def test_package_api_cannot_be_used_by_employee_or_narrower_reviewer(monkeypatch):
    import hashlib
    from fastapi.testclient import TestClient
    from compliance_agent.api import app
    registry = {hashlib.sha256(role.encode()).hexdigest(): {'subject': role, 'role': role}
                for role in ['employee', 'compliance']}
    monkeypatch.setenv('COMPLIANCE_IDENTITIES_JSON', json.dumps(registry))
    client = TestClient(app)
    for role in ['employee', 'compliance']:
        headers = {'X-Compliance-Token': role}
        assert client.post('/governance/publication/job/package', json={'as_of': '2026-11-15'}, headers=headers).status_code == 403
        assert client.get('/governance/publication/packages/id', headers=headers).status_code == 403
