import json
from pathlib import Path
import runpy
import pytest
from compliance_agent import release_gate
from compliance_agent.graph_store import load_default_graph
from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph


@pytest.fixture
def integrated(tmp_path,monkeypatch):
    for relative in release_gate.RELEASE_FILES+['src/core.py']:
        path=tmp_path/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('fixture',encoding='utf-8')
    (tmp_path/'reports').mkdir()
    (tmp_path/'docs').mkdir()
    (tmp_path/'docs/acceptance-ledger.json').write_text(json.dumps({'items':[{'id':x,'status':'passed'} for x in ['03.02','06.02']]}))
    monkeypatch.setattr(release_gate,'configured',lambda:True)
    report={'status':'passed','real_model_called':True,'release_fingerprint':release_gate.snapshot(tmp_path)['fingerprint'],
        'model_identity_fingerprint':release_gate.model_identity()}
    (tmp_path/'reports/model-integration.json').write_text(json.dumps(report))
    return tmp_path


def test_freeze_requires_matching_real_integration_and_final_mode(integrated):
    with pytest.raises(ValueError,match='release_freeze_required'):
        release_gate.require_final_acceptance(integrated,'neo4j','model')
    frozen=release_gate.freeze(integrated)
    assert frozen==release_gate.freeze(integrated)
    assert release_gate.require_final_acceptance(integrated,'neo4j','model')['fingerprint']==frozen['fingerprint']
    with pytest.raises(ValueError,match='final_requires'):
        release_gate.require_final_acceptance(integrated,'local','lexical')
    (integrated/'src/core.py').write_text('changed')
    with pytest.raises(ValueError,match='stale'):release_gate.require_final_acceptance(integrated,'neo4j','model')


def test_fixture_evidence_and_unaccepted_model_items_cannot_freeze(integrated):
    path=integrated/'reports/model-integration.json'
    report=json.loads(path.read_text());report['real_model_called']=False;path.write_text(json.dumps(report))
    with pytest.raises(ValueError,match='passed_real_model'):release_gate.freeze(integrated)
    report['real_model_called']=True;path.write_text(json.dumps(report))
    (integrated/'docs/acceptance-ledger.json').write_text(json.dumps({'items':[]}))
    with pytest.raises(ValueError,match='acceptance_items'):release_gate.freeze(integrated)


def test_config_required_before_freeze(integrated,monkeypatch):
    monkeypatch.setattr(release_gate,'configured',lambda:False)
    with pytest.raises(ValueError,match='configuration_required'):release_gate.freeze(integrated)
    assert not (integrated/'reports/release-freeze.json').exists()


def test_model_identity_change_invalidates_integration_and_holdout_is_first_run_only(integrated,monkeypatch):
    current=release_gate.require_integrated_release(integrated)
    release_gate.claim_holdout_run(integrated,current)
    original=(integrated/'reports/holdout-run.json').read_bytes()
    with pytest.raises(ValueError,match='already_started'):release_gate.claim_holdout_run(integrated,current)
    assert (integrated/'reports/holdout-run.json').read_bytes()==original
    monkeypatch.setenv('COMPLIANCE_LLM_MODEL','changed-model')
    with pytest.raises(ValueError,match='provider_or_name_changed'):release_gate.freeze(integrated)


def test_eval_corpus_filter_covers_inventory_business_tools_and_dependencies(monkeypatch):
    runner=runpy.run_path(str(Path(__file__).resolve().parents[1]/'scripts/evaluate_suite.py'))
    base=load_default_graph().dataset.clauses[0]
    extra=base.model_copy(update={'id':'UNRELEASED-ADMIN-FIXTURE'})
    monkeypatch.setattr(Neo4jReadOnlyGraph,'active_clauses',lambda self:[base,extra])
    monkeypatch.setattr(Neo4jReadOnlyGraph,'clauses_for_matter',lambda self,matter:[base,extra])
    inputs=[]
    def dependencies(self,ids):inputs.extend(ids);return [base,extra]
    monkeypatch.setattr(Neo4jReadOnlyGraph,'dependency_clauses',dependencies)
    graph=runner['ReleasedNeo4jGraph'](object(),release_ids={base.id})
    assert graph.active_clauses()==graph.clauses_for_matter('采购')==[base]
    assert graph.dependency_clauses([base.id,extra.id])==[base]
    assert inputs==[base.id]
