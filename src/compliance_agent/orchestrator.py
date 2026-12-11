from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .qa_engine import ComplianceQA, QAResult
from .security import ReadOnlyCypherValidator


@dataclass
class AgentState:
    question: str
    retries: int = 0
    max_retries: int = 2
    events: list[str] = field(default_factory=list)
    result: QAResult | None = None
    human_handoff: bool = False
    security_reason: str | None = None
    error_type: str | None = None


class ComplianceOrchestrator:
    """Execute the compiled LangGraph for both local and Neo4j QA backends."""

    def __init__(self, qa: ComplianceQA):
        self.qa = qa
        self.cypher_validator = ReadOnlyCypherValidator()
        from .langgraph_flow import build_langgraph
        self.flow = build_langgraph(qa)

    def run(self, question: str, context=None) -> AgentState:
        from .execution import current_execution,Execution
        if current_execution.get() is not None:return self._run(question,context)
        binding=current_execution.set(Execution())
        try:return self._run(question,context)
        finally:current_execution.reset(binding)

    def _run(self,question,context):
        initial={"question": question}
        if context is not None:initial['context']=context
        outcome = self.flow.invoke(initial)
        return AgentState(question=question, result=outcome["result"],
                          events=outcome["events"], retries=max(outcome["attempts"] - 1, 0),
                          human_handoff=outcome["human_handoff"],error_type=outcome.get('error_type') or None)

    def validate_generated_cypher(self, state: AgentState, query: str) -> bool:
        state.events.append("cypher_validate")
        check = self.cypher_validator.validate(query)
        if check.allowed:
            return True
        state.retries += 1
        state.security_reason = check.reason
        state.events.append(f"cypher_rejected:{check.reason}")
        if state.retries > state.max_retries:
            state.human_handoff = True
            state.events.append("handoff:cypher_budget_exhausted")
        return False
