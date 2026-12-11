from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from compliance_agent.api import ask, health, AskRequest


def main() -> None:
    print(health())
    result = ask(AskRequest(question="采购金额超过10万元需要哪些审批？"))
    print(result.model_dump_json(ensure_ascii=False, indent=2))


if __name__ == "__main__": main()
