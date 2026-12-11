from __future__ import annotations

import json
from pathlib import Path
from .orchestrator import ComplianceOrchestrator


def evaluate(orchestrator: ComplianceOrchestrator, path: str | Path) -> dict:
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip(): rows.append(json.loads(line))
    answered = sourced = expected_hit = 0
    by_category: dict[str, dict[str, int]] = {}
    for row in rows:
        result = orchestrator.run(row["question"]).result
        assert result is not None
        expected = set(row.get("expected_clause_ids", []))
        found = {item.clause_id for item in result.evidence}
        answered += result.status == "answered"
        sourced += bool(result.evidence) == bool(row.get("requires_source"))
        expected_hit += expected.issubset(found)
        stat = by_category.setdefault(row["category"], {"total": 0, "expected_hit": 0})
        stat["total"] += 1; stat["expected_hit"] += expected.issubset(found)
    total = len(rows) or 1
    return {"total": len(rows), "answer_rate": round(answered / total, 4), "source_expectation_rate": round(sourced / total, 4), "expected_clause_recall": round(expected_hit / total, 4), "by_category": by_category}
