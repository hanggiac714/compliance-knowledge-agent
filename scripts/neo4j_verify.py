from __future__ import annotations

import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def main() -> int:
    try:
        from neo4j import GraphDatabase
    except ImportError:
        print("NEO4J_DRIVER_MISSING: pip install -r requirements.txt")
        return 2
    uri = os.getenv("NEO4J_URI", "bolt://localhost:7688")
    driver = GraphDatabase.driver(uri, auth=(os.getenv("NEO4J_USERNAME", "neo4j"), os.getenv("NEO4J_PASSWORD", "set-your-own-local-password")))
    try:
        with driver.session(database=os.getenv("NEO4J_DATABASE", "neo4j")) as session:
            counts = session.run("MATCH (n) RETURN labels(n)[0] AS label, count(n) AS count ORDER BY label").data()
            sample = session.run("MATCH (c:Clause)-[:SUPPORTED_BY]->(d:SourceDocument) RETURN c.id AS clause_id, d.name AS source LIMIT 5").data()
        print({"counts": counts, "sample_evidence": sample})
        return 0
    except Exception as exc:
        print(f"NEO4J_VERIFY_FAILED error={type(exc).__name__}: {exc}")
        return 1
    finally:
        driver.close()


if __name__ == "__main__": raise SystemExit(main())
