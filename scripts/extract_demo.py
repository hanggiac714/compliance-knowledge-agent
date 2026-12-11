from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from compliance_agent.extraction import extract_directory


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    for clause in extract_directory(root / "data/policies/raw"):
        print(f"{clause.clause_id} | {clause.title} | {clause.text}")
        print(f"  source={clause.source_path}:{clause.text_line}")


if __name__ == "__main__":
    main()
