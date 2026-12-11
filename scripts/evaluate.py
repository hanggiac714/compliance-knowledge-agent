from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from compliance_agent.evaluation import evaluate
from compliance_agent.graph_store import load_default_graph
from compliance_agent.qa_engine import ComplianceQA
from compliance_agent.orchestrator import ComplianceOrchestrator


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    report = evaluate(ComplianceOrchestrator(ComplianceQA(load_default_graph())), root / "data/eval/questions.jsonl")
    output = root / "reports/eval-baseline.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__": main()
