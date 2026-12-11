from __future__ import annotations
from typing import TypedDict
from langgraph.graph import END, START, StateGraph
from .qa_engine import ComplianceQA, QAResult
from .execution import ExecutionStopped, consume, node as execution_node
from .model_client import ModelTransportError


class FlowState(TypedDict, total=False):
    question: str
    result: QAResult
    status: str
    intent: str
    answer: str
    evidence: list[dict]
    human_handoff: bool
    events: list[str]
    attempts: int
    error_type: str
    retryable: bool
    context: object


def build_langgraph(qa: ComplianceQA, max_attempts: int = 3):
    if not 1 <= max_attempts <= 5:
        raise ValueError("max_attempts must be between 1 and 5")

    def route(state):
        return {"events": ["route", "entity_link"], "attempts": 0, "human_handoff": False}

    def query(state):
        attempts = state["attempts"] + 1
        try:
            if attempts > 1: consume('retries')
            result = qa.answer(state["question"],state['context']) if 'context' in state else qa.answer(state["question"])
            plan_events=[]
            if result.plan.get('provider')=='model':
                plan_events=['model_plan_validated']
                if result.plan.get('decision')=='execute':
                    plan_events += ['read_tool:'+t['operation'] for t in result.plan.get('tasks',[])]
            return {"result": result, "attempts": attempts, "error_type": "",
                    "events": state["events"] + plan_events + [f"answer:{result.intent}"]}
        except ExecutionStopped:
            raise
        except ModelTransportError as exc:
            return {"attempts":attempts,"error_type":type(exc).__name__,"retryable":False,
                    "events":state['events']+['model_transport_budget_exhausted']}
        except (ConnectionError, TimeoutError) as exc:
            return {"attempts": attempts, "error_type": type(exc).__name__, "retryable": True,
                    "events": state["events"] + ["query_failed"]}
        except Exception as exc:
            # Neo4j transport exceptions use its own hierarchy; unknown failures never retry.
            from neo4j.exceptions import ServiceUnavailable, SessionExpired
            transient = isinstance(exc, (ServiceUnavailable, SessionExpired))
            return {"attempts": attempts, "retryable": transient,
                    "error_type": type(exc).__name__, "events": state["events"] + ["query_failed"]}

    def after_query(state):
        if state.get("error_type"):
            return "query" if state.get('retryable') and state["attempts"] < max_attempts else "handoff"
        result = state["result"]
        if result.status == "clarification":
            return "clarify"
        return "verify" if result.status == "answered" else "handoff"

    def verify(state):
        result = state["result"]
        valid = bool(result.evidence) and all(e.text and e.source_id and e.version_id for e in result.evidence)
        if valid and hasattr(qa,'graph'):
            try:
                current={c.id:c for c in qa.graph.active_clauses()}
                valid=all(e.clause_id in current and current[e.clause_id].text==e.text
                    and current[e.clause_id].version_id==e.version_id
                    and current[e.clause_id].source_id==e.source_id for e in result.evidence)
            except ExecutionStopped:
                raise
            except Exception:
                valid=False
        return {"events": state["events"] + ["evidence_verified" if valid else "evidence_rejected"],
                "status": "answered" if valid else "no_answer"}

    def clarify(state):
        return {"status": "clarification", "events": state["events"] + ["clarification"]}

    def handoff(state):
        return {"status": "no_answer", "human_handoff": True, "events": state["events"] + ["handoff"]}

    def finish(state):
        result = state.get("result")
        if state.get("human_handoff"):
            result = QAResult("no_answer", "unknown", "暂时无法取得足够制度依据，请转人工确认。")
        return {"result": result, "status": result.status, "intent": result.intent,
                "answer": result.answer, "evidence": [e.__dict__ for e in result.evidence]}

    graph = StateGraph(FlowState)
    for name, node in [("route", route), ("query", query), ("verify", verify),
                       ("clarify", clarify), ("handoff", handoff), ("finish", finish)]:
        def measured(state, fn=node, label=name):
            with execution_node(label):
                return fn(state)
        graph.add_node(name, measured)
    graph.add_edge(START, "route")
    graph.add_edge("route", "query")
    graph.add_conditional_edges("query", after_query, {n: n for n in ["query", "verify", "clarify", "handoff"]})
    graph.add_conditional_edges("verify", lambda s: "finish" if s["status"] == "answered" else "handoff",
                                {"finish": "finish", "handoff": "handoff"})
    graph.add_edge("clarify", "finish")
    graph.add_edge("handoff", "finish")
    graph.add_edge("finish", END)
    return graph.compile()
