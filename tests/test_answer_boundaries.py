from compliance_agent.graph_store import load_default_graph
from compliance_agent.qa_engine import ComplianceQA


def test_approval_order_is_preserved_in_answer():
    result = ComplianceQA(load_default_graph()).answer("采购金额超过10万元需要哪些审批？")
    assert result.answer.index("部门负责人") < result.answer.index("采购负责人") < result.answer.index("财务负责人")


def test_unknown_matter_does_not_borrow_procurement_materials():
    result = ComplianceQA(load_default_graph()).answer("员工落户需要哪些材料？")
    assert result.status == "clarification"
    assert result.evidence == []


def test_simplified_review_is_not_exemption():
    result = ComplianceQA(load_default_graph()).answer("标准合同没有改核心条款，还需要完整法务审核吗？")
    assert "简化审核" in result.answer
    assert "无需审核" not in result.answer
