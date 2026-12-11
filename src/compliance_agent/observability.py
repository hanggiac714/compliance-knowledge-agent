"""Content-free structured spans, persisted and exported across worker processes."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import time
import uuid

context=ContextVar('compliance_trace',default=None)
exporting=ContextVar('compliance_trace_export',default=False)
attributes=ContextVar('compliance_span_attributes',default=None)
NAMES={'http.request','agent.node','db.relational','db.neo4j','model.request','ingestion.task',
       'knowledge.publish','knowledge.projection','task.link','execution.summary'}
KEYS={'method','status_code','node','backend','template','config_id','job_id','revision','task_kind',
      'operation',
      'linked_trace_id','execution_id','status','model_calls','wire_calls','tool_calls','retries','budget_rejected',
      'prompt_tokens','completion_tokens','total_tokens','cost_status','cost_amount','currency','queue_age_seconds'}


def enabled():return os.getenv('COMPLIANCE_OBSERVABILITY','off')=='on'


@dataclass(frozen=True)
class TraceContext:
    trace_id:str
    span_id:str|None=None


def safe(values):
    result={}
    for key,value in values.items():
        if key not in KEYS:continue
        if type(value) in {int,bool}:result[key]=value
        elif type(value) is float and math.isfinite(value):result[key]=value
        elif isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9_.:\-]{1,80}',value):result[key]=value
    return result


def annotate(**values):
    current=attributes.get()
    if current is not None:current.update(safe(values))


@contextmanager
def storage():
    from .relational import connect,runtime_backend
    from .settings import ROOT
    token=exporting.set(True)
    try:
        with connect(Path(os.getenv('COMPLIANCE_TRACE_DB',str(ROOT/'data/runtime/traces.sqlite3'))),runtime_backend()) as conn:yield conn
    finally:exporting.reset(token)


SCHEMA=[
    'CREATE TABLE IF NOT EXISTS trace_spans (span_id TEXT PRIMARY KEY,trace_id TEXT NOT NULL,parent_span_id TEXT,name TEXT NOT NULL,started_at DOUBLE PRECISION NOT NULL,duration_ms DOUBLE PRECISION NOT NULL,attributes TEXT NOT NULL,error_type TEXT)',
    'CREATE INDEX IF NOT EXISTS trace_spans_lookup ON trace_spans(trace_id,started_at)',
    'CREATE TABLE IF NOT EXISTS task_traces (kind TEXT NOT NULL,task_key TEXT NOT NULL,trace_id TEXT NOT NULL,parent_span_id TEXT,queued_at DOUBLE PRECISION NOT NULL,PRIMARY KEY(kind,task_key))',
]


def install_schema():
    from .relational import begin_write,runtime_backend
    with storage() as conn:
        begin_write(conn)
        for statement in SCHEMA:conn.execute(statement)
        if runtime_backend()=='postgres':
            version=conn.execute('SELECT version FROM state_schema WHERE id=1').fetchone()[0]
            if version not in {3,4}:raise ValueError('schema3_required_before_observability')
            conn.execute('UPDATE state_schema SET version=4 WHERE id=1 AND version=3')


def emit(record):
    try:
        with storage() as conn:
            conn.execute('INSERT INTO trace_spans VALUES(?,?,?,?,?,?,?,?)',
                (record['span_id'],record['trace_id'],record['parent_span_id'],record['name'],record['started_at'],
                 record['duration_ms'],json.dumps(safe(record['attributes'])),record['error_type']))
    except Exception:
        # Export failure never changes a committed business result. Safe fallback
        # is separate from the main store and explicitly reported by the dashboard.
        from .settings import ROOT
        path=ROOT/'data/runtime/trace-export-failures.jsonl';path.parent.mkdir(parents=True,exist_ok=True)
        try:
            with path.open('a',encoding='utf-8') as output:output.write(json.dumps(record)+'\n')
        except OSError:pass


@contextmanager
def span(name,**values):
    if not enabled() or exporting.get():yield {};return
    if name in {'db.relational','db.neo4j'} and context.get() is None:yield {};return
    if name not in NAMES:raise ValueError('unregistered_trace_span')
    parent=context.get() or TraceContext(uuid.uuid4().hex)
    identity=uuid.uuid4().hex;data=safe(values)
    token=context.set(TraceContext(parent.trace_id,identity));attr_token=attributes.set(data)
    started=time.time();clock=time.monotonic();error=None
    try:yield data
    except BaseException as failure:
        error=type(failure).__name__;raise
    finally:
        context.reset(token);attributes.reset(attr_token)
        emit(dict(trace_id=parent.trace_id,span_id=identity,parent_span_id=parent.span_id,name=name,started_at=started,
            duration_ms=round((time.monotonic()-clock)*1000,3),attributes=safe(data),error_type=error))


def capture_task(conn,kind,key):
    if not enabled():return
    current=context.get()
    if current:
        conn.execute('INSERT INTO task_traces VALUES(?,?,?,?,?) ON CONFLICT(kind,task_key) DO NOTHING',
                     (kind,key,current.trace_id,current.span_id,time.time()))


@contextmanager
def task_span(kind,key,**values):
    if not enabled():yield {};return
    with storage() as conn:row=conn.execute('SELECT * FROM task_traces WHERE kind=? AND task_key=?',(kind,str(key))).fetchone()
    caller=context.get();parent=TraceContext(row['trace_id'],row['parent_span_id']) if row else (caller or TraceContext(uuid.uuid4().hex))
    if caller and caller.trace_id!=parent.trace_id:
        with span('task.link',linked_trace_id=parent.trace_id,**values):pass
    token=context.set(parent)
    try:
        with span('ingestion.task' if kind=='ingestion' else 'knowledge.projection',
                  queue_age_seconds=max(0,time.time()-row['queued_at']) if row else None,**values) as data:yield data
    finally:context.reset(token)


def read_trace(identity,limit=2000):
    if not re.fullmatch('[0-9a-f]{32}',identity):raise ValueError('invalid_trace_id')
    with storage() as conn:rows=conn.execute('SELECT * FROM trace_spans WHERE trace_id=? ORDER BY started_at LIMIT ?', (identity,limit+1)).fetchall()
    return dict(trace_id=identity,complete=len(rows)<=limit,spans=[dict(row)|{'attributes':json.loads(row['attributes'])} for row in rows[:limit]])
