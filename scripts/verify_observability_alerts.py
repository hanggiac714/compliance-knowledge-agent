"""Verify local alert rules after explicit HTTP fault exercise, no messages sent."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.observability import span,context
from compliance_agent.api import ask,AskRequest
from compliance_agent.execution import Execution,Limits
from compliance_agent.operations import metrics
from compliance_agent.settings import ROOT
from compliance_agent.admin_api import queue
from compliance_agent.contracts import PolicyVersion
from compliance_agent.observability import storage
import uuid
import time

with span('http.request',method='POST',operation='controlled_budget_fault'):
    trace_id=context.get().trace_id
    result=ask(AskRequest(question='采购金额20万元需要谁审批？'),execution=Execution(Limits(model_calls=0)))
snapshot=metrics()
tasks=queue()
with span('http.request',method='POST',operation='controlled_queue_age'):
    job=tasks.register_file('queue-age-synthetic.txt',b'Known synthetic queue age fixture.',
        PolicyVersion(id='V-AGE-'+uuid.uuid4().hex,policy_id='P-AGE-'+uuid.uuid4().hex,status='active',effective_from='2026-01-01'),
        '合成队列龄演练',['employee'],'synthetic-observability',extract_after_parse=False)['id']
with storage() as conn:conn.execute('UPDATE task_traces SET queued_at=? WHERE kind=? AND task_key=?',(time.time()-120,'ingestion',job))
snapshot=metrics()
tasks.cancel(job,'synthetic-observability','合成队列龄演练结束取消')
rules={alert['rule'] for alert in snapshot['alerts']}
model_alert=next((a for a in snapshot['alerts'] if a['rule']=='dependency_error_rate' and a['signal']=='model.request'),None)
checks=dict(budget_fault_recorded=result.execution['failure']=='budget_exceeded:model_calls',budget_alert='budget_rejection' in rules,
    model_fault_alert=model_alert is not None,model_alert_has_trace_ids=bool(model_alert and model_alert['trace_ids']),
    unknown_cost_executions_not_hidden=snapshot['costs']['unknown_executions']>0,
    exporter_not_recursively_failing=snapshot['export_fallback_records_at_least']==0,
    queue_age_alert='queue_age' in rules and snapshot['queue']['oldest_seconds']>=120)
report=dict(passed=all(checks.values()),checks=checks,budget_trace_id=trace_id,metrics=snapshot,
    scope='Computed local alerts over explicit HTTP provider faults and server-side zero-model-budget injection; not a production incident or external notification')
(ROOT/'reports/career-observability-alerts.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report));assert report['passed']
