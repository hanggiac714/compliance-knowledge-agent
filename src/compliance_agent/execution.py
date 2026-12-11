"""Request-scoped, content-free execution accounting for the read-only QA path."""
from contextvars import ContextVar
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Event, BoundedSemaphore
import json
import time
import uuid


class ExecutionStopped(RuntimeError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class Limits:
    model_calls: int = 3
    tool_calls: int = 48
    evidence_bytes: int = 65536
    retries: int = 2
    seconds: float = 90


@dataclass
class Execution:
    limits: Limits = field(default_factory=Limits)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    started: float = field(default_factory=time.monotonic)
    cancelled: Event = field(default_factory=Event)
    counts: dict = field(default_factory=lambda: dict(model_calls=0, tool_calls=0, evidence_bytes=0, retries=0))
    nodes: list = field(default_factory=list)
    usages: list = field(default_factory=list)
    model_attempts: list = field(default_factory=list)
    failure: str | None = None

    def check(self):
        if self.cancelled.is_set():
            raise ExecutionStopped('cancelled')
        if time.monotonic() - self.started >= self.limits.seconds:
            raise ExecutionStopped('deadline_exceeded')

    def consume(self, kind, count=1):
        self.check()
        if count < 0 or self.counts[kind] + count > getattr(self.limits, kind):
            raise ExecutionStopped('budget_exceeded:' + kind)
        self.counts[kind] += count

    def snapshot(self):
        from .model_cost import calculate
        cost=calculate(self.usages,self.model_attempts)
        return dict(execution_id=self.id, counts=dict(self.counts), limits=self.limits.__dict__,
                    duration_ms=round((time.monotonic()-self.started)*1000, 3),
                    nodes=list(self.nodes), model_usage=list(self.usages),
                    model_attempts=list(self.model_attempts),
                    cost_status=cost['status'],cost=cost, failure=self.failure)


current_execution = ContextVar('compliance_execution', default=None)
# Per-process admission. Slot belongs to the actual synchronous worker, not its caller.
admission = BoundedSemaphore(4)


def consume(kind, count=1):
    execution = current_execution.get()
    if execution:
        execution.consume(kind, count)


def check():
    execution = current_execution.get()
    if execution:
        execution.check()


def evidence_budget(evidence):
    consume('evidence_bytes', len(json.dumps([x.__dict__ for x in evidence], ensure_ascii=False).encode('utf-8')))


@contextmanager
def node(name):
    execution = current_execution.get()
    started = time.monotonic()
    try:
        check()
        from .observability import span
        with span('agent.node',node=name):yield
        check()
    finally:
        if execution:
            execution.nodes.append(dict(node=name, duration_ms=round((time.monotonic()-started)*1000, 3)))


def record_usage(usage,config_id=None):
    execution = current_execution.get()
    if execution:
        allowed = {k: v for k, v in (usage if isinstance(usage,dict) else {}).items()
                   if k in {'prompt_tokens', 'completion_tokens', 'total_tokens'} and type(v) is int and v >= 0}
        item=dict(status='reported' if allowed else 'unknown', **allowed)
        if config_id:
            from datetime import datetime,timezone
            item.update(config_id=config_id,observed_date=datetime.now(timezone.utc).date().isoformat())
        execution.usages.append(item)
        from .observability import annotate
        annotate(**allowed)
