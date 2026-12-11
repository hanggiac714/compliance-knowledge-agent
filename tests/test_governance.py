from datetime import date
import hashlib
import json
import pytest
from fastapi.testclient import TestClient
from compliance_agent.contracts import Clause, PolicyDataset, SourceDocument, PolicyVersion
from compliance_agent.graph_store import ComplianceGraph
from compliance_agent.governance import (ImpactRequest, ConflictScanRequest, impact_analysis,
                                        conflict_candidates, CatalogueBudgetExceeded)
from compliance_agent.governance_store import (GovernanceStore, DecisionRequest, StaleEvidence,
                                              ReviewConflict)

DAY = date(2026, 11, 15)


def clause(identity, *, dependencies=(), roles=(), **kwargs):
    return Clause(id=identity, version_id='V', source_id='D', title=identity,
                  text='合成审批制度：'+','.join(roles), applies_to=['合成采购'],
                  dependencies=list(dependencies), approval_roles=list(roles),
                  approval_steps=[{'order': i, 'role': r} for i, r in enumerate(roles, 1)], **kwargs)


def graph(clauses, role='compliance'):
    return ComplianceGraph(PolicyDataset(documents=[SourceDocument(id='D', name='synthetic', uri='fixture')],
        versions=[PolicyVersion(id='V', policy_id='P', effective_from=date(2026, 1, 1), status='active')],
        clauses=clauses), as_of=DAY, role=role)


def test_reverse_impact_finds_shortest_paths_and_terminates_cycles():
    g = graph([clause('A', dependencies=['C']), clause('B', dependencies=['A']),
               clause('C', dependencies=['B']), clause('D', dependencies=['A', 'C'])])
    result = impact_analysis(g, ImpactRequest(clause_id='A', as_of=DAY))
    assert result['complete']
    assert {c['clause_id']: c['distance'] for c in result['impacts']} == {'B': 1, 'D': 1, 'C': 2}
    assert next(c for c in result['impacts'] if c['clause_id'] == 'C')['path'] == ['A', 'B', 'C']
    assert all(c['evidence']['version_id'] == 'V' for c in result['impacts'])


def test_impact_does_not_traverse_or_disclose_hidden_intermediate():
    g = graph([clause('A'), clause('SECRET', dependencies=['A'], allowed_roles=['admin']),
               clause('C', dependencies=['SECRET'])])
    result = impact_analysis(g, ImpactRequest(clause_id='A', as_of=DAY))
    assert not result['impacts'] and 'SECRET' not in json.dumps(result)
    with pytest.raises(KeyError):
        impact_analysis(g, ImpactRequest(clause_id='SECRET', as_of=DAY))


def test_impact_depth_and_result_limits_are_explicit():
    g = graph([clause('A'), clause('B', dependencies=['A']), clause('C', dependencies=['B'])])
    for kwargs, limit in [({'max_depth': 1}, 'max_depth'), ({'max_results': 1}, 'max_results')]:
        result = impact_analysis(g, ImpactRequest(clause_id='A', as_of=DAY, **kwargs))
        assert not result['complete'] and result['limits_reached'] == [limit]
        assert len(result['impacts']) == 1
    huge = graph([clause(str(i)) for i in range(501)])
    with pytest.raises(CatalogueBudgetExceeded):
        impact_analysis(huge, ImpactRequest(clause_id='1', as_of=DAY))


def test_approval_candidates_require_intersecting_amounts_and_scopes():
    g = graph([clause('A', roles=['经理'], amount_condition={'operator': 'lte', 'value': 100000}),
               clause('B', roles=['总监'], amount_condition={'operator': 'gt', 'value': 100000})])
    assert not conflict_candidates(g, ConflictScanRequest(as_of=DAY))['candidates']
    g.dataset.clauses[1].amount_condition.operator = 'gte'
    candidates = conflict_candidates(g, ConflictScanRequest(as_of=DAY))['candidates']
    assert len(candidates) == 1 and candidates[0]['interpretation'] == 'candidate_requires_human_review'
    assert len(candidates[0]['sides']) == 2
    g.dataset.clauses[0].applicable_departments = ['部门A']
    g.dataset.clauses[1].applicable_departments = ['部门B']
    assert not conflict_candidates(g, ConflictScanRequest(as_of=DAY))['candidates']


def test_complementary_materials_are_not_conflicts_and_order_difference_is_candidate():
    g = graph([clause('A', required_materials=['发票']), clause('B', required_materials=['合同'])])
    assert not conflict_candidates(g, ConflictScanRequest(as_of=DAY))['candidates']
    g = graph([clause('A', roles=['经理', '总监']), clause('B', roles=['总监', '经理'])])
    report = conflict_candidates(g, ConflictScanRequest(as_of=DAY))
    assert report['candidates'][0]['kind'] == 'approval_order_difference'
    limited = conflict_candidates(graph([clause('A', roles=['甲']), clause('B', roles=['乙']),
                                        clause('C', roles=['丙'])]),
                                  ConflictScanRequest(as_of=DAY, max_candidates=1, max_pairs=2))
    assert not limited['complete'] and len(limited['candidates']) == 1
    assert set(limited['limits_reached']) == {'max_pairs', 'max_candidates'}


def test_candidate_payload_removes_invisible_dependency_identifiers():
    g = graph([clause('A', roles=['经理'], dependencies=['HIDDEN']), clause('B', roles=['总监']),
               clause('HIDDEN', allowed_roles=['admin'])])
    result = conflict_candidates(g, ConflictScanRequest(as_of=DAY))
    assert len(result['candidates']) == 1
    assert 'HIDDEN' not in json.dumps(result)


def test_broader_role_case_is_redacted_again_for_narrower_reviewer(tmp_path):
    clauses = [clause('A', roles=['经理'], dependencies=['HIDDEN']), clause('B', roles=['总监']),
               clause('HIDDEN', allowed_roles=['admin'])]
    admin = graph(clauses, role='admin')
    candidates = conflict_candidates(admin, ConflictScanRequest(as_of=DAY))['candidates']
    assert 'HIDDEN' in json.dumps(candidates)
    store = GovernanceStore(tmp_path/'governance.sqlite3')
    identity = store.register(candidates)[0]
    narrow = {c.id: c for c in graph(clauses).active_clauses()}
    item = store.get(identity)
    store.authorize(item, narrow)
    assert 'HIDDEN' not in json.dumps(store.present(item, narrow))
    request = DecisionRequest(expected_revision=0, decision='needs_revision', reason='需要核对审批适用条件')
    assert 'HIDDEN' not in json.dumps(store.decide(identity, request, 'reviewer', narrow))


def test_durable_cases_deduplicate_decisions_cas_and_reject_stale_evidence(tmp_path):
    g = graph([clause('A', roles=['经理']), clause('B', roles=['总监'])])
    candidates = conflict_candidates(g, ConflictScanRequest(as_of=DAY))['candidates']
    store = GovernanceStore(tmp_path/'governance.sqlite3')
    identity = store.register(candidates)[0]
    store.register(candidates)
    visible = {c.id: c for c in g.active_clauses()}
    assert len(store.list_visible(visible, DAY)) == 1
    assert not store.list_visible({'A': visible['A']}, DAY)
    assert not store.list_visible(visible, date(2026, 11, 16))
    request = DecisionRequest(expected_revision=0, decision='compatible', reason='两份规定需要同时履行')
    result = store.decide(identity, request, 'reviewer-one', visible)
    assert result['revision'] == 1 and result['events'][0]['actor'] == 'reviewer-one'
    with pytest.raises(ReviewConflict):
        store.decide(identity, request, 'reviewer-two', visible)
    assert GovernanceStore(store.path).get(identity)['state'] == 'compatible'
    visible['A'] = visible['A'].model_copy(update={'text': '已发生变更'})
    with pytest.raises(StaleEvidence):
        store.authorize(result, visible)
    with pytest.raises(KeyError):
        store.authorize(result, {})


def test_api_enforces_roles_dates_immutable_actor_and_staleness(monkeypatch, tmp_path):
    from compliance_agent.api import app
    from compliance_agent import governance_api
    g = graph([clause('A', roles=['经理']), clause('B', roles=['总监'], allowed_roles=['admin'])])
    monkeypatch.setattr(governance_api, 'build_graph', lambda as_of, role: ComplianceGraph(g.dataset, as_of, role))
    monkeypatch.setenv('COMPLIANCE_GOVERNANCE_DB', str(tmp_path/'governance.sqlite3'))
    registry = {hashlib.sha256(role.encode()).hexdigest(): {'subject': 'subject-'+role, 'role': role}
                for role in ['employee', 'compliance', 'admin']}
    monkeypatch.setenv('COMPLIANCE_IDENTITIES_JSON', json.dumps(registry))
    client = TestClient(app)
    body = {'as_of': str(DAY)}
    assert client.post('/governance/conflicts/scan', json=body).status_code == 401
    assert client.post('/governance/conflicts/scan', json=body, headers={'X-Compliance-Token': 'employee'}).status_code == 403
    admin = {'X-Compliance-Token': 'admin'}
    report = client.post('/governance/conflicts/scan', json=body, headers=admin).json()
    identity = report['registered_case_ids'][0]
    compliance = {'X-Compliance-Token': 'compliance'}
    assert client.get('/governance/conflicts', params=body, headers=compliance).json()['cases'] == []
    path = '/governance/conflicts/'+identity
    assert client.get(path, params=body, headers=compliance).status_code == 404
    request = {'expected_revision': 0, 'decision': 'needs_revision', 'reason': '需要明确适用条件与审批边界'}
    assert client.post(path+'/decide', params=body, json=request | {'actor': 'fake'}, headers=admin).status_code == 422
    result = client.post(path+'/decide', params=body, json=request, headers=admin)
    assert result.status_code == 200 and result.json()['events'][0]['actor'] == 'subject-admin'
    assert client.post(path+'/decide', params=body, json=request, headers=admin).status_code == 409
    g.dataset.clauses[0].text = '审批原文已经变化'
    assert client.get(path, params=body, headers=admin).status_code == 409
