from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import json

from .contracts import Clause, PolicyDataset, AmountCondition
from .versioning import current_clauses
from datetime import date


@dataclass(frozen=True)
class Evidence:
    clause_id: str
    title: str
    text: str
    source_id: str
    source_name: str
    source_uri: str
    page: int | None
    version_id: str
    line_start: int | None = None
    line_end: int | None = None
    original_uri: str | None = None
    original_location: dict | None = None


class ComplianceGraph:
    """可替换 Neo4j 的确定性查询层。

    该层只读，先用本地 JSON 保证数据契约和业务查询可复现；后续 Neo4j
    适配器需要返回相同的 Evidence 结构，Agent 上层无需改业务逻辑。
    """

    def __init__(self, dataset: PolicyDataset, as_of: date | None = None, role: str | None = None):
        self.dataset = dataset
        self.as_of = as_of
        self.role = role
        self._source_by_id = {x.id: x for x in dataset.documents}
        self._version_by_id = {x.id: x for x in dataset.versions}

    @classmethod
    def from_json(cls, path: str | Path) -> "ComplianceGraph":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(PolicyDataset.model_validate(data))

    def evidence_for_clause(self, clause: Clause) -> Evidence:
        source = self._source_by_id[clause.source_id]
        return Evidence(
            clause_id=clause.id,
            title=clause.title,
            text=clause.text,
            source_id=source.id,
            source_name=source.name,
            source_uri=source.uri,
            page=clause.location.page if clause.location and clause.location.page else source.page,
            version_id=clause.version_id,
            line_start=clause.location.line_start if clause.location else None,
            line_end=clause.location.line_end if clause.location else None,
            original_uri=source.original_uri,
            original_location={key:getattr(clause.location,key) for key in ['page','paragraph','table','row'] if getattr(clause.location,key) is not None} if source.original_uri and clause.location else None,
        )

    def active_clauses(self) -> list[Clause]:
        rows = current_clauses(self.dataset, self.as_of)
        return [x for x in rows if self.role is None or not x.allowed_roles or self.role in x.allowed_roles or self.role == "admin"]

    def find_by_matter(self, matter: str) -> list[Evidence]:
        return [self.evidence_for_clause(x) for x in self.active_clauses() if matter in x.applies_to]

    def clauses_for_matter(self,matter:str)->list[Clause]:
        return [c for c in self.active_clauses() if matter in c.applies_to]

    def dependency_clauses(self, clause_ids):
        visible = {c.id:c for c in self.active_clauses()}
        target_ids = {target for identity in clause_ids if identity in visible
                      for target in visible[identity].dependencies}
        return [visible[identity] for identity in sorted(target_ids) if identity in visible]

    def find_approval_path(self, matter: str, amount: float | None = None) -> list[Evidence]:
        results = []
        for clause in self.active_clauses():
            if matter not in clause.applies_to or not clause.approval_roles:
                continue
            if amount is not None and clause.amount_condition:
                matches = (clause.amount_condition.overlaps(amount) if isinstance(amount, AmountCondition)
                           else clause.amount_condition.matches(amount))
                if not matches:
                    continue
            results.append(self.evidence_for_clause(clause))
        return results

    def required_materials(self, matter: str) -> dict[str, list[str]]:
        return {x.id: x.required_materials for x in self.active_clauses() if matter in x.applies_to and x.required_materials}

    def find_by_risk(self, risk: str) -> list[Evidence]:
        return [self.evidence_for_clause(x) for x in self.active_clauses() if risk in x.risks]

    def payment_preconditions(self) -> list[Evidence]:
        return [
            self.evidence_for_clause(x)
            for x in self.active_clauses()
            if any("付款" in matter for matter in x.applies_to)
        ]


def load_default_graph() -> ComplianceGraph:
    root = Path(__file__).resolve().parents[2]
    return ComplianceGraph.from_json(root / "data/policies/sample_policies.json")
