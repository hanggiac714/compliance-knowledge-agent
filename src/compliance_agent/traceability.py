"""从实际条款关系生成证据边，不推断数据库中不存在的流程边。"""
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class EvidenceEdge:
    source: str
    relation: str
    target: str
    clause_id: str


def evidence_paths(graph, evidence) -> list[dict]:
    selected = {item.clause_id for item in evidence}
    if not selected:
        return []
    if hasattr(graph, "relationship_paths"):
        return graph.relationship_paths(sorted(selected))
    edges = []
    visible_ids = {c.id for c in graph.active_clauses()}
    for clause in graph.active_clauses():
        if clause.id not in selected:
            continue
        edges.append(EvidenceEdge(clause.id, "SUPPORTED_BY", clause.source_id, clause.id))
        edges.append(EvidenceEdge(clause.version_id, "HAS_CLAUSE", clause.id, clause.id))
        for relation, values in (
            ("APPLIES_TO", clause.applies_to),
            ("REQUIRES_APPROVAL_BY", clause.approval_roles),
            ("REQUIRES_MATERIAL", clause.required_materials),
            ("TRIGGERS_RISK", clause.risks),
            ("HAS_EXCEPTION", clause.exceptions),
            ("HAS_EXCEPTION_DECISION", [r.condition for r in clause.exception_rules]),
            ("APPLICABLE_IN", clause.applicable_departments),
            ("APPLICABLE_FOR", clause.applicable_business_roles),
            ("REQUIRES_PRECONDITION", clause.preconditions),
            ("DEPENDS_ON", [identity for identity in clause.dependencies if identity in visible_ids]),
        ):
            edges.extend(EvidenceEdge(clause.id, relation, value, clause.id) for value in values)
    return [asdict(edge) for edge in edges]
