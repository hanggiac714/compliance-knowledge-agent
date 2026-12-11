import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from compliance_agent.extraction import extract_directory


def test_markdown_extraction_keeps_source_line():
    root = Path(__file__).parents[1]
    clauses = extract_directory(root / "data/policies/raw")
    assert len(clauses) == 10
    assert any("100000" in item.text and item.text_line > item.heading_line for item in clauses)
