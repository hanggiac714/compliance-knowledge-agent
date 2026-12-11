import asyncio
import json
from threading import Event, Thread, BoundedSemaphore
import pytest
from fastapi import HTTPException
from compliance_agent import api, execution


@pytest.fixture(autouse=True)
def isolated_log(monkeypatch, tmp_path):
    monkeypatch.setenv('COMPLIANCE_EXECUTION_LOG', str(tmp_path/'execution.jsonl'))
    monkeypatch.setenv('COMPLIANCE_AUDIT_PATH', str(tmp_path/'audit.jsonl'))


def test_budget_denial_never_returns_partial_evidence():
    run = execution.Execution(limits=execution.Limits(evidence_bytes=1))
    result = api.ask(api.AskRequest(question='采购需要哪些审批？'), execution=run)
    assert result.status == 'no_answer' and result.evidence == []
    assert result.execution['failure'] == 'budget_exceeded:evidence_bytes'


def test_retries_share_the_original_budget(monkeypatch):
    from compliance_agent.orchestrator import ComplianceOrchestrator
    class BrokenQA:
        calls = 0
        def answer(self, *args):
            self.calls += 1
            raise ConnectionError('sensitive internal content')
    qa = BrokenQA()
    run = execution.Execution(limits=execution.Limits(retries=1))
    binding = execution.current_execution.set(run)
    try:
        with pytest.raises(execution.ExecutionStopped, match='retries'):
            ComplianceOrchestrator(qa).run('question')
    finally:
        execution.current_execution.reset(binding)
    assert qa.calls == 2 and run.counts['retries'] == 1


def test_model_usage_allowlist_and_unknown_cost():
    run = execution.Execution()
    binding = execution.current_execution.set(run)
    try:
        execution.record_usage({'prompt_tokens': 10, 'total_tokens': 15, 'api_key': 'secret'})
        execution.record_usage(None)
    finally:
        execution.current_execution.reset(binding)
    assert run.usages == [{'status':'reported','prompt_tokens':10,'total_tokens':15}, {'status':'unknown'}]
    assert run.snapshot()['cost_status'] == 'unknown_not_priced'


def test_cancelled_worker_holds_slot_until_actual_return(monkeypatch):
    entered, release = Event(), Event()
    monkeypatch.setattr(execution, 'admission', BoundedSemaphore(1))
    def blocked(*args):
        entered.set()
        assert release.wait(5)
        execution.check()
    monkeypatch.setattr(api, '_ask', blocked)
    run = execution.Execution()
    results = []
    worker = Thread(target=lambda: results.append(api.ask(api.AskRequest(question='x'), execution=run)))
    worker.start()
    try:
        assert entered.wait(5)
        run.cancelled.set()
        with pytest.raises(HTTPException) as error:
            api.ask(api.AskRequest(question='other'))
        assert error.value.status_code == 429
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive()
    assert results[0].execution['failure'] == 'cancelled'
    assert execution.admission.acquire(blocking=False)
    execution.admission.release()


def test_trace_contains_no_question_token_or_provider_error(monkeypatch, tmp_path):
    def fail(*args):
        raise ValueError('secret-provider-error-body')
    monkeypatch.setattr(api, '_ask', fail)
    with pytest.raises(ValueError):
        api.ask(api.AskRequest(question='private-question'), 'private-token')
    content = (tmp_path/'execution.jsonl').read_text()
    assert all(x not in content for x in ['secret-provider-error-body','private-question','private-token'])
    assert json.loads(content)['failure'] == 'ValueError'


def test_expired_deadline_prevents_graph_creation(monkeypatch):
    def forbidden(*args):
        pytest.fail('work must not start after deadline')
    monkeypatch.setattr(api, '_ask', forbidden)
    result = api.ask(api.AskRequest(question='x'), execution=execution.Execution(limits=execution.Limits(seconds=0)))
    assert result.execution['failure'] == 'deadline_exceeded'


def test_http_disconnect_cooperatively_stops_worker(monkeypatch):
    observed = []
    def fake_ask(*args, execution):
        assert execution.cancelled.wait(5)
        observed.append(execution.cancelled.is_set())
        return 'stopped'
    class Disconnected:
        async def is_disconnected(self): return True
    monkeypatch.setattr(api, 'ask', fake_ask)
    assert asyncio.run(api.ask_http(api.AskRequest(question='x'), Disconnected(), None)) == 'stopped'
    assert observed == [True]
