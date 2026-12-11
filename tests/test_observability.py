from datetime import date
import json
import pytest
from compliance_agent.observability import span,context,TraceContext,read_trace,install_schema,capture_task,task_span
from compliance_agent.model_cost import calculate


@pytest.fixture
def trace_store(monkeypatch,tmp_path):
    path=tmp_path/'state.db'
    monkeypatch.setenv('COMPLIANCE_OBSERVABILITY','on')
    monkeypatch.setenv('COMPLIANCE_RELATIONAL_BACKEND','sqlite')
    monkeypatch.setenv('COMPLIANCE_STATE_SELECTION',str(tmp_path/'no-selection'))
    monkeypatch.setenv('COMPLIANCE_TRACE_DB',str(path))
    install_schema()
    return path


def test_export_parent_child_and_default_redaction(trace_store):
    with span('http.request',method='POST',question='private-body',api_key='private-key'):
        identity=context.get().trace_id
        with pytest.raises(ValueError):
            with span('model.request',config_id='a'*64):raise ValueError('private-provider-body')
    result=read_trace(identity)
    spans={row['name']:row for row in result['spans']}
    assert len(result['spans'])==2 and spans['model.request']['parent_span_id']==spans['http.request']['span_id']
    assert spans['model.request']['error_type']=='ValueError'
    assert 'private' not in json.dumps(result)


def test_task_mapping_resumes_after_new_context(trace_store):
    from compliance_agent.relational import connect
    with span('http.request',method='POST'):
        identity=context.get().trace_id
        with connect(trace_store) as conn:capture_task(conn,'ingestion','a'*64)
    assert context.get() is None
    with task_span('ingestion','a'*64,job_id='a'*64):
        with span('model.request',config_id='b'*64):pass
    names=[row['name'] for row in read_trace(identity)['spans']]
    assert 'ingestion.task' in names and 'model.request' in names and context.get() is None


def test_cost_dated_rates_and_unknowns(monkeypatch,tmp_path):
    path=tmp_path/'prices.json';monkeypatch.setenv('COMPLIANCE_MODEL_PRICE_FILE',str(path))
    usage=[dict(config_id='a'*64,observed_date='2026-11-21',prompt_tokens=1000,completion_tokens=500)]
    assert calculate(usage,[{}])['amount'] is None
    path.write_text(json.dumps(dict(schema_version=1,prices=[dict(config_id='a'*64,effective_from='2026-11-01',currency='CNY',input_per_million='2',output_per_million='4'),
        dict(config_id='a'*64,effective_from='2026-12-01',currency='CNY',input_per_million='999',output_per_million='999')])) )
    assert calculate(usage,[{}])['amount']=='0.00400000'
    assert calculate(usage,[{},{}])['reason']=='usage_missing_for_attempts'
    assert calculate([dict(config_id='a'*64,observed_date='2026-11-21',total_tokens=1000)],[{}])['amount'] is None


def test_export_does_not_recursively_trace_itself(trace_store):
    with span('http.request',method='GET'):identity=context.get().trace_id
    assert [r['name'] for r in read_trace(identity)['spans']]==['http.request']


def test_truncated_metrics_cannot_claim_complete_cost(trace_store,tmp_path):
    from compliance_agent.ingestion import IngestionQueue
    from compliance_agent.operations import metrics
    IngestionQueue(trace_store,tmp_path)
    for _ in range(2):
        with span('execution.summary',cost_status='calculated_from_reported_usage',cost_amount=.004,currency='CNY'):pass
    result=metrics(limit=1)
    assert result['complete'] is False and result['costs']['complete'] is False
