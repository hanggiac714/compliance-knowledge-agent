from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from compliance_agent.graph_store import load_default_graph
from compliance_agent.qa_engine import ComplianceQA


def main() -> None:
    qa = ComplianceQA(load_default_graph())
    for question in ["采购金额超过10万元需要哪些审批？", "采购付款前需要完成哪些前置条件？", "这个业务需要谁审批？", "海外并购项目需要哪条制度审批？"]:
        result = qa.answer(question)
        print(f"Q: {question}\nA[{result.status}/{result.intent}]: {result.answer}")
        print("EVIDENCE:", [item.clause_id for item in result.evidence])


if __name__ == "__main__":
    main()
