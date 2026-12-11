from compliance_agent.extraction import extract_markdown_clauses
from compliance_agent.extraction_review import review_extraction, save_review, replay_review


def test_multiline_clause_is_not_truncated(tmp_path):
    path = tmp_path / "policy.md"
    path.write_text("# 制度\n## 审核\n必须财务审核。\n\n例外需书面确认。\n## 材料\n提交发票。", encoding="utf-8")
    rows = extract_markdown_clauses(path, "TEST")
    assert len(rows) == 2
    assert "例外需书面确认。" in rows[0].text
    assert rows[0].text_line == 3


def test_hallucinated_fact_is_rejected_and_replayable(tmp_path):
    record = review_extraction("采购由财务审批。", {"facts": [{"kind": "role", "value": "总经理", "quote": "总经理审批"}]})
    assert record["status"] == "rejected"
    assert replay_review(save_review(tmp_path, record)) == record


def test_grounded_fact_still_requires_review():
    record = review_extraction("采购由财务审批。", {"facts": [{"kind": "role", "value": "财务", "quote": "财务审批"}]})
    assert record["status"] == "pending_review"
    assert record["errors"] == []
