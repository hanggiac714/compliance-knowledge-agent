from __future__ import annotations

import json
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from compliance_agent.graph_store import load_default_graph
from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph
from compliance_agent.qa_engine import ComplianceQA


def main() -> int:
    try:
        from neo4j import GraphDatabase
    except ImportError:
        print("NEO4J_DRIVER_MISSING"); return 2
    root = Path(__file__).resolve().parents[1]
    rows = [json.loads(line) for line in (root / "data/eval/questions.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    local = ComplianceQA(load_default_graph())
    uri = os.getenv("NEO4J_URI", "bolt://localhost:7688")
    driver = GraphDatabase.driver(uri, auth=(os.getenv("NEO4J_USERNAME", "neo4j"), os.getenv("NEO4J_PASSWORD", "set-your-own-local-password")))
    remote = ComplianceQA(Neo4jReadOnlyGraph(driver, os.getenv("NEO4J_DATABASE", "neo4j")))
    mismatches = []
    for row in rows:
        left = {x.clause_id for x in local.answer(row["question"]).evidence}
        right = {x.clause_id for x in remote.answer(row["question"]).evidence}
        if left != right:
            mismatches.append({"id": row["id"], "local": sorted(left), "neo4j": sorted(right)})
    driver.close()
    print(f"BACKEND_COMPARE total={len(rows)} mismatches={len(mismatches)}")
    if mismatches: print(json.dumps(mismatches, ensure_ascii=False, indent=2))
    return 1 if mismatches else 0


if __name__ == "__main__": raise SystemExit(main())
