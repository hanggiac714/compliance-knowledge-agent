from __future__ import annotations
from .relational import runtime_backend

from functools import lru_cache
from datetime import date
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from .backend import build_graph
from .orchestrator import ComplianceOrchestrator
from .qa_engine import ComplianceQA
from .traceability import evidence_paths
from .access import principal_from_token
import os
from .audit import append_audit, make_audit_event
from .sessions import SessionStore, SessionAccessDenied, SessionConflict
from .settings import ROOT
from .comparison import CompareRequest, compare_versions
from .admin_api import router as admin_router
from .contracts import BusinessContext
from .governance_api import router as governance_router
from .knowledge_store import ProjectionUnavailable


def session_store():
    from pathlib import Path
    return SessionStore(Path(os.getenv('COMPLIANCE_SESSION_DB', str(ROOT/'data/runtime/sessions.sqlite3'))),backend=runtime_backend())


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, max_length=100)
    as_of: date | None = None
    context: BusinessContext | None = None


class EvidenceResponse(BaseModel):
    clause_id: str
    title: str
    text: str
    source_id: str
    source_name: str
    source_uri: str
    page: int | None
    version_id: str
    line_start: int | None = None
    line_end: int | None = None
    original_uri: str | None = None
    original_location: dict | None = None


class AskResponse(BaseModel):
    status: str
    intent: str
    answer: str
    needs_clarification: bool
    human_handoff: bool
    events: list[str]
    evidence: list[EvidenceResponse]
    relationship_paths: list[dict] = Field(default_factory=list)
    as_of: date | None = None
    subject: str | None = None
    query_plan: dict = Field(default_factory=dict)
    facts: list[dict] = Field(default_factory=list)
    rule_judgments: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    exception_evaluations: list[dict] = Field(default_factory=list)
    business_context: dict = Field(default_factory=dict)
    execution: dict = Field(default_factory=dict)


@lru_cache(maxsize=1)
def get_orchestrator() -> ComplianceOrchestrator:
    return ComplianceOrchestrator(ComplianceQA(build_graph()))


app = FastAPI(title="规知图谱制度问答 Agent", version="0.1.0")
app.include_router(admin_router)
app.include_router(governance_router)


@app.middleware('http')
async def trace_http(connection,call_next):
    from .observability import enabled,context,TraceContext,span
    import uuid
    if not enabled():return await call_next(connection)
    identity=uuid.uuid4().hex;token=context.set(TraceContext(identity))
    try:
        with span('http.request',method=connection.method) as data:
            response=await call_next(connection)
            data['status_code']=response.status_code
            data['operation']=getattr(connection.scope.get('route'),'name','unmatched')
            response.headers['X-Compliance-Trace-ID']=identity
            return response
    finally:context.reset(token)


@app.post('/compare')
def compare(request:CompareRequest,x_compliance_token:str|None=Header(default=None)):
    principal=principal_from_token(x_compliance_token)
    if x_compliance_token and principal is None:
        raise HTTPException(status_code=401,detail='invalid_compliance_identity')
    return compare_versions(request,principal.role if principal else 'employee')


@app.get("/health")
def health() -> dict[str, str]:
    backend = os.getenv("COMPLIANCE_GRAPH_BACKEND", "local")
    return {"status": "ok", "mode": backend, "scope": "process_liveness"}


@app.get('/ready')
def ready():
    graph = None
    try:
        relational_backend=runtime_backend()
        if relational_backend=='postgres':
            from .relational import require_schema
            require_schema(None)
        graph = build_graph(role='employee')
        count = len(graph.active_clauses())
        if not count:
            raise ValueError('no_visible_policies')
        from .semantic import semantic_enabled,encoder_for
        semantic_status='off'
        if semantic_enabled():
            encoder_for(os.getenv('COMPLIANCE_SEMANTIC_MODEL_DIR',str(ROOT/'.models/bge-small-zh-v1.5')))
            semantic_status='local_bge_runtime_ready'
        return {'status':'ready','visible_clauses':count,'scope':'graph_readiness',
                'semantic_status':semantic_status,
                'relational_backend':relational_backend,
                'model_configured':all(bool(os.getenv(k)) for k in
                    ['COMPLIANCE_LLM_BASE_URL','COMPLIANCE_LLM_API_KEY','COMPLIANCE_LLM_MODEL'])}
    except Exception:
        raise HTTPException(status_code=503,detail='service_dependency_not_ready') from None
    finally:
        if graph is not None and hasattr(graph,'close'):graph.close()


def _ask(request: AskRequest, x_compliance_token: str | None = Header(default=None)) -> AskResponse:
    if not isinstance(x_compliance_token, (str, type(None))):
        x_compliance_token = None  # Direct Python calls do not resolve FastAPI Header defaults.
    principal = principal_from_token(x_compliance_token)
    if x_compliance_token is not None and principal is None:
        raise HTTPException(status_code=401, detail="invalid_compliance_identity")
    role = principal.role if principal else "employee"
    if request.session_id and principal is None:
        raise HTTPException(status_code=401, detail='identity_required_for_session')
    orchestrator = ComplianceOrchestrator(ComplianceQA(build_graph(request.as_of, role)))
    graph = orchestrator.qa.graph
    effective = request.question
    context=request.context
    applicable_date = str(request.as_of or date.today())
    try:
        snapshot = None
        if request.session_id:
            snapshot = session_store().read(request.session_id,principal,applicable_date)
            if snapshot['pending']:
                effective = snapshot['pending'] + "；用户补充：" + request.question
                previous=snapshot['pending_context']
                provided=request.context.model_dump(exclude_none=True) if request.context else {}
                context=BusinessContext.model_validate(previous|provided|{'conditions':previous.get('conditions',{})|provided.get('conditions',{})})
        current_request = request.model_copy(update={"question": effective,'context':context})
        result = answer_request(orchestrator, current_request, principal.subject if principal else None)
        if hasattr(graph,'assert_current'):graph.assert_current()
        if request.session_id:
            session_store().save(request.session_id,principal,applicable_date,snapshot['revision'],
                effective if result.needs_clarification else None,request.question,result.status,result.answer,
                context.model_dump(mode='json') if result.needs_clarification and context else {})
        return result
    except SessionAccessDenied as exc:
        raise HTTPException(status_code=403,detail=str(exc)) from None
    except SessionConflict as exc:
        raise HTTPException(status_code=409,detail=str(exc)) from None
    except ProjectionUnavailable:
        raise HTTPException(status_code=503,detail='knowledge_projection_not_ready_retry_later') from None
    finally:
        if hasattr(graph, "close"):
            graph.close()


@app.get('/sessions/{session_id}')
def session_history(session_id:str,x_compliance_token:str|None=Header(default=None)):
    principal=principal_from_token(x_compliance_token)
    if principal is None:
        raise HTTPException(status_code=401,detail='identity_required')
    try:return {'turns':session_store().history(session_id,principal)}
    except SessionAccessDenied as exc:
        raise HTTPException(status_code=403,detail=str(exc)) from None


def answer_request(orchestrator, request, subject=None):
    state = orchestrator.run(request.question,request.context)
    from .execution import current_execution
    execution = current_execution.get()
    if execution and state.error_type:
        execution.failure = state.error_type
    assert state.result is not None
    # Audit write failure fails the request rather than claiming an unrecorded answer.
    append_audit(os.getenv('COMPLIANCE_AUDIT_PATH',str(ROOT/'data/runtime/qa-audit.jsonl')),
                 make_audit_event(request.question,state,role=orchestrator.qa.graph.role,
                                  subject=subject,as_of=request.as_of or date.today()))
    return AskResponse(
        status=state.result.status,
        intent=state.result.intent,
        answer=state.result.answer,
        needs_clarification=state.result.needs_clarification,
        human_handoff=state.human_handoff,
        events=state.events,
        evidence=[EvidenceResponse(**item.__dict__) for item in state.result.evidence],
        relationship_paths=evidence_paths(orchestrator.qa.graph, state.result.evidence),
        as_of=request.as_of or date.today(),
        subject=subject,
        query_plan=state.result.plan,
        facts=state.result.facts,
        rule_judgments=state.result.rule_judgments,
        limitations=state.result.limitations,
        exception_evaluations=state.result.exception_evaluations,
        business_context=request.context.model_dump(mode='json') if request.context else {},
    )


def ask(request: AskRequest, x_compliance_token: str | None = None, *, execution=None) -> AskResponse:
    from .execution import Execution, ExecutionStopped, admission, current_execution
    import json
    from pathlib import Path
    execution = execution or Execution()
    if not admission.acquire(blocking=False):
        raise HTTPException(status_code=429, detail='query_capacity_exhausted')
    binding = current_execution.set(execution)
    try:
        try:
            execution.check()
            result = _ask(request, x_compliance_token)
            execution.check()
        except ExecutionStopped as error:
            execution.failure = error.reason
            result = AskResponse(status='no_answer', intent='execution_stopped', answer='本次查询已停止，请缩小问题范围或稍后重试。',
                                 needs_clarification=False, human_handoff=True, events=[error.reason], evidence=[])
        except Exception as error:
            # Only class names, never provider payloads, questions or credentials.
            execution.failure = type(error).__name__
            raise
        result.execution = execution.snapshot()
        return result
    finally:
        try:
            from .observability import span
            cost=execution.snapshot()['cost']
            with span('execution.summary',execution_id=execution.id,model_calls=execution.counts['model_calls'],
                wire_calls=sum(a.get('wire_started',True) for a in execution.model_attempts),
                tool_calls=execution.counts['tool_calls'],retries=execution.counts['retries'],
                budget_rejected=bool(execution.failure and execution.failure.startswith('budget_exceeded')),
                cost_status=cost['status'],cost_amount=float(cost['amount']) if cost['amount'] is not None else None,
                currency=cost.get('currency')):pass
            path = Path(os.getenv('COMPLIANCE_EXECUTION_LOG', str(ROOT/'data/runtime/executions.jsonl')))
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('a', encoding='utf-8') as output:
                output.write(json.dumps(execution.snapshot(), ensure_ascii=False)+'\n')
        finally:
            current_execution.reset(binding)
            admission.release()


from fastapi import Request


@app.post('/ask', response_model=AskResponse)
async def ask_http(request: AskRequest, connection: Request, x_compliance_token: str | None = Header(default=None)):
    import asyncio
    from .execution import Execution
    execution = Execution()
    worker = asyncio.create_task(asyncio.to_thread(ask, request, x_compliance_token, execution=execution))
    # Do not cancel a running thread or release its admission slot on disconnect.
    # Blocking provider/graph I/O finishes under its own timeout; next boundary stops.
    try:
        while not worker.done():
            if await connection.is_disconnected():
                execution.cancelled.set()
            await asyncio.wait({worker}, timeout=0.1)
        return worker.result()
    except asyncio.CancelledError:
        execution.cancelled.set()
        # Retrieve exceptions from the still-running worker without cancelling it.
        worker.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)
        raise
