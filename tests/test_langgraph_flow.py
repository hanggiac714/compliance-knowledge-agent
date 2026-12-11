import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from compliance_agent.graph_store import load_default_graph
from compliance_agent.langgraph_flow import build_langgraph
from compliance_agent.qa_engine import ComplianceQA


def test_langgraph_flow_produces_state_and_events():
    graph = build_langgraph(ComplianceQA(load_default_graph()))
    state = graph.invoke({"question": "采购付款前需要完成哪些前置条件？"})
    assert state["status"] == "answered"
    assert state["evidence"][0]["clause_id"] == "CLAUSE-PAYMENT-001"
    assert state["events"] == ["route", "entity_link", "answer:precondition", "evidence_verified"]


def test_transient_query_failure_retries_and_stops():
    class FailingQA:
        calls = 0
        def answer(self, question):
            self.calls += 1
            raise TimeoutError("backend timeout")
    qa = FailingQA()
    state = build_langgraph(qa).invoke({"question": "采购审批"})
    assert qa.calls == 3
    assert state["human_handoff"]
    assert state["evidence"] == []


def test_answer_without_source_is_rejected():
    from compliance_agent.qa_engine import QAResult
    class UngroundedQA:
        def answer(self, question):
            return QAResult("answered", "approval", "直接付款")
    state = build_langgraph(UngroundedQA()).invoke({"question": "付款"})
    assert state["human_handoff"]
    assert "evidence_rejected" in state["events"]
    assert state["answer"] != "直接付款"


def test_permanent_error_records_actual_attempt_count():
    class InvalidQA:
        calls=0
        def answer(self,question):
            self.calls+=1
            raise ValueError('invalid backend data')
    qa=InvalidQA()
    state=build_langgraph(qa).invoke({'question':'采购审批'})
    assert qa.calls==1 and state['attempts']==1
    assert state['human_handoff']
