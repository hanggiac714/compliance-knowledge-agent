"""Bounded operational snapshot and explicit local alerts; never policy text."""
import json
import time
import math
from .observability import storage,read_trace


def percentile(values,percent):
    if not values:return None
    values=sorted(values);return round(values[min(len(values)-1,max(0,math.ceil(percent*len(values))-1))],3)


def metrics(window_seconds=3600,limit=10000):
    now=time.time()
    with storage() as conn:
        rows=[dict(row) for row in conn.execute('SELECT name,duration_ms,attributes,error_type,trace_id FROM trace_spans WHERE started_at>=? ORDER BY started_at DESC LIMIT ?',
            (now-window_seconds,limit+1))]
        queued=[dict(row) for row in conn.execute("SELECT j.state,t.queued_at FROM jobs j LEFT JOIN task_traces t ON t.kind='ingestion' AND t.task_key=j.id WHERE j.managed=1 AND j.state IN ('queued','extracting') LIMIT 1001")]
    complete=len(rows)<=limit and len(queued)<=1000
    rows=rows[:limit];queued=queued[:1000]
    for row in rows:row['attributes']=json.loads(row['attributes'])
    groups={}
    for name in sorted({row['name'] for row in rows}):
        items=[r for r in rows if r['name']==name];durations=[r['duration_ms'] for r in items]
        errors=sum(bool(r['error_type']) or r['attributes'].get('status_code',0)>=500 for r in items)
        groups[name]=dict(samples=len(items),errors=errors,error_rate=errors/len(items),p50_ms=percentile(durations,.5),p95_ms=percentile(durations,.95))
    summaries=[r['attributes'] for r in rows if r['name']=='execution.summary']
    costs={};unknown=0
    for item in summaries:
        if item.get('cost_status')=='calculated_from_reported_usage' and item.get('currency') and 'cost_amount' in item:
            costs[item['currency']]=costs.get(item['currency'],0)+item['cost_amount']
        else:unknown+=1
    ages=[max(0,now-row['queued_at']) for row in queued if row['queued_at'] is not None]
    alerts=[]
    for name in ['http.request']:
        stats=groups.get(name,{})
        if stats.get('samples',0)>=3 and stats.get('error_rate',0)>=.5:
            alerts.append(dict(rule='dependency_error_rate',signal=name,threshold=.5,minimum_samples=3,observed=stats['error_rate'],
                trace_ids=list(dict.fromkeys(r['trace_id'] for r in rows if r['name']==name and (r['error_type'] or r['attributes'].get('status_code',0)>=500)))[:5]))
    for identity in sorted({r['attributes'].get('config_id') for r in rows if r['name']=='model.request' and r['attributes'].get('config_id')}):
        calls=[r for r in rows if r['name']=='model.request' and r['attributes'].get('config_id')==identity]
        failures=[r for r in calls if r['error_type']]
        if len(calls)>=3 and len(failures)/len(calls)>=.5:
            alerts.append(dict(rule='dependency_error_rate',signal='model.request',config_id=identity,threshold=.5,
                minimum_samples=3,observed=len(failures)/len(calls),trace_ids=list(dict.fromkeys(r['trace_id'] for r in failures))[:5]))
    if ages and max(ages)>60:alerts.append(dict(rule='queue_age',signal='managed_ingestion',threshold_seconds=60,observed_seconds=round(max(ages),3)))
    budget_rejections=sum(bool(r.get('budget_rejected')) for r in summaries)
    if budget_rejections:alerts.append(dict(rule='budget_rejection',signal='execution.summary',observed=budget_rejections))
    from .settings import ROOT
    fallback=ROOT/'data/runtime/trace-export-failures.jsonl'
    fallback_records=0
    if fallback.is_file():
        with fallback.open(encoding='utf-8') as source:
            for _ in source:
                fallback_records+=1
                if fallback_records>=10000:break
    if fallback_records:alerts.append(dict(rule='telemetry_export_failure',observed_at_least=fallback_records))
    return dict(window_seconds=window_seconds,complete=complete,groups=groups,budget_rejections=budget_rejections,
        queue=dict(observed_tasks=len(queued),oldest_seconds=round(max(ages),3) if ages else None,age_unknown=sum(row['queued_at'] is None for row in queued)),
        costs=dict(calculated_partial_by_currency=costs,unknown_executions=unknown,complete=unknown==0 and complete and fallback_records==0),alerts=alerts,
        export_fallback_records_at_least=fallback_records,
        limitations=['Metrics are bounded local diagnostics, not production SLO proof.','Calculated subtotals exclude unknown costs; currencies are never converted.'])
