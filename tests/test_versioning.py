import sys
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from compliance_agent.graph_store import load_default_graph
from compliance_agent.versioning import current_clauses


def test_current_clauses_respect_effective_date():
    dataset = load_default_graph().dataset
    assert len(current_clauses(dataset, date(2026, 1, 1))) == 9
    assert [c.id for c in current_clauses(dataset, date(2025, 12, 31))] == ["CLAUSE-PROC-2025-001"]
    assert current_clauses(dataset, date(2024, 12, 31)) == []
