from __future__ import annotations
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from compliance_agent.graph_store import load_default_graph
from compliance_agent.cypher_export import export_cypher


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    output = root / "data/generated/compliance_import.cypher"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(export_cypher(load_default_graph().dataset), encoding="utf-8")
    print(f"WROTE {output} statements={len(output.read_text(encoding='utf-8').splitlines())}")


if __name__ == "__main__":
    main()
