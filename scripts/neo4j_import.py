from __future__ import annotations
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from compliance_agent.graph_store import load_default_graph
from compliance_agent.neo4j_importer import import_dataset
from compliance_agent.settings import neo4j_driver, neo4j_database


def main():
    root = Path(__file__).resolve().parents[1]
    driver = neo4j_driver()
    try:
        report = import_dataset(driver, load_default_graph().dataset, root, neo4j_database())
        output = root / "reports/neo4j-import.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("NEO4J_IMPORT_OK", json.dumps(report))
    except Exception as exc:
        print("NEO4J_IMPORT_FAILED", type(exc).__name__)
        raise
    finally:
        driver.close()


if __name__ == "__main__": main()
