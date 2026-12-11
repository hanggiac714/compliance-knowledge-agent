import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from compliance_agent.graph_store import load_default_graph
from compliance_agent.qa_engine import ComplianceQA


def test_qa_returns_traceable_approval_answer():
    result = ComplianceQA(load_default_graph()).answer("采购金额超过10万元需要哪些审批？")
    assert result.status == "answered"
    assert result.intent == "approval_path"
    assert result.evidence[0].source_id == "DOC-PROC-2026"


def test_qa_handles_unknown_and_clarification():
    qa = ComplianceQA(load_default_graph())
    assert qa.answer("海外并购项目需要哪条制度审批？").status == "no_answer"
    assert qa.answer("这个业务需要谁审批？").needs_clarification
