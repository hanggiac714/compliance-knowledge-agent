from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from compliance_agent.graph_store import load_default_graph


def main() -> None:
    graph = load_default_graph()
    print("[采购审批]")
    for item in graph.find_approval_path("采购", amount=120000):
        print(f"- {item.title}: {item.text}（来源：{item.source_name} p.{item.page}）")
    print("\n[采购付款前置条件]")
    for item in graph.payment_preconditions():
        print(f"- {item.title}: {item.text}（来源：{item.source_name} p.{item.page}）")
    print("\n[采购材料]")
    print(graph.required_materials("采购"))


if __name__ == "__main__":
    main()
