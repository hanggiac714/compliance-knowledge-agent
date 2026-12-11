"""Read-only impact and structural review candidates over role/date-visible clauses."""
from collections import deque
from dataclasses import asdict
from datetime import date
import hashlib
import json
from pydantic import Field
from .contracts import Contract


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def clause_digest(clause):
    return digest(clause.model_dump(mode='json'))


class ImpactRequest(Contract):
    clause_id: str = Field(min_length=1, max_length=150)
    as_of: date
    max_depth: int = Field(default=4, ge=1, le=8)
    max_results: int = Field(default=50, ge=1, le=100)


class ConflictScanRequest(Contract):
    as_of: date
    max_pairs: int = Field(default=5000, ge=1, le=10000)
    max_candidates: int = Field(default=50, ge=1, le=100)


class CatalogueBudgetExceeded(ValueError):
    pass


def visible_catalogue(graph):
    clauses = graph.active_clauses()
    # Neo4j's active-clause template caps at 1000. Refuse at 500 rather than
    # accepting a possibly silently capped graph as a complete governance scan.
    if len(clauses) > 500:
        raise CatalogueBudgetExceeded('visible_catalogue_exceeds_500')
    return {c.id: c for c in sorted(clauses, key=lambda c: c.id)}


def evidence(graph, clause):
    item = graph.evidence_for_clause(clause)
    if (item.clause_id, item.version_id, item.source_id, item.text) != (
            clause.id, clause.version_id, clause.source_id, clause.text):
        raise ValueError('governance_evidence_changed')
    return asdict(item)


def impact_analysis(graph, request):
    visible = visible_catalogue(graph)
    if request.clause_id not in visible:
        raise KeyError('not_visible_or_not_found')
    reverse = {identity: [] for identity in visible}
    for clause in visible.values():
        for dependency in set(clause.dependencies):
            if dependency in visible:
                reverse[dependency].append(clause.id)
    queue = deque([(request.clause_id, [request.clause_id])])
    visited = {request.clause_id}
    impacts, limits = [], set()
    while queue:
        current, path = queue.popleft()
        for dependent in sorted(reverse[current]):
            if dependent in visited:
                continue
            if len(path) > request.max_depth:
                limits.add('max_depth')
                continue
            if len(impacts) >= request.max_results:
                limits.add('max_results')
                continue
            visited.add(dependent)
            next_path = path + [dependent]
            clause = visible[dependent]
            impacts.append({'clause_id': dependent, 'version_id': clause.version_id,
                            'matters': clause.applies_to, 'distance': len(path),
                            'path': next_path, 'evidence': evidence(graph, clause)})
            queue.append((dependent, next_path))
    paths = [{'dependent': impact['path'][i], 'relation': 'DEPENDS_ON',
              'dependency': impact['path'][i-1]}
             for impact in impacts for i in range(1, len(impact['path']))]
    unique = {digest(p): p for p in paths}
    return {'status': 'partial' if limits else 'complete', 'complete': not limits,
            'as_of': str(request.as_of), 'seed': evidence(graph, visible[request.clause_id]),
            'impacts': impacts, 'relationship_paths': list(unique.values()),
            'limits_reached': sorted(limits), 'visible_clause_count': len(visible),
            'scope': 'visible_effective_dependency_graph',
            'limitations': ['仅分析当前身份可见的已入库依赖；无路径不等于没有实际业务影响。',
                           '结果提示需复核的下游制度，不认定违规、不自动修改或发布条款。']}


def scopes_overlap(a, b):
    return not a or not b or bool(set(a) & set(b))


def conflict_candidates(graph, request):
    visible = visible_catalogue(graph)
    clauses = list(visible.values())
    candidates, compared, limits = [], 0, set()
    for index, left in enumerate(clauses):
        for right in clauses[index+1:]:
            if compared >= request.max_pairs:
                limits.add('max_pairs')
                break
            compared += 1
            shared = sorted(set(left.applies_to) & set(right.applies_to))
            if not shared or not scopes_overlap(left.applicable_departments, right.applicable_departments):
                continue
            if not scopes_overlap(left.applicable_business_roles, right.applicable_business_roles):
                continue
            if left.amount_condition and right.amount_condition and not left.amount_condition.overlaps(right.amount_condition):
                continue
            # Different material lists may be complementary; do not label them
            # conflicts. Different approval requirements are review candidates,
            # never an automatic legal contradiction or authority decision.
            if not left.approval_roles or not right.approval_roles or left.approval_roles == right.approval_roles:
                continue
            if len(candidates) >= request.max_candidates:
                limits.add('max_candidates')
                continue
            snapshots = {c.id: clause_digest(c) for c in [left, right]}
            payload = {'as_of': str(request.as_of), 'clause_fingerprints': snapshots,
                       'kind': 'approval_order_difference' if set(left.approval_roles) == set(right.approval_roles)
                       else 'approval_requirement_difference',
                       'shared_matters': shared,
                       'sides': [{'clause': c.model_dump(mode='json') | {
                           'dependencies': [identity for identity in c.dependencies if identity in visible]},
                           'evidence': evidence(graph, c)}
                                 for c in [left, right]],
                       'interpretation': 'candidate_requires_human_review',
                       'limitations': ['适用条件存在交集不证明实际语境完全相同；差异可能互补或存在例外。',
                                      '只覆盖结构化审批要求及顺序，不覆盖任意自然语言语义冲突。']}
            candidates.append({'id': digest(payload), **payload})
        if 'max_pairs' in limits:
            break
    return {'status': 'partial' if limits else 'complete', 'complete': not limits,
            'as_of': str(request.as_of), 'candidates': candidates,
            'compared_pairs': compared, 'limits_reached': sorted(limits),
            'coverage': 'visible_effective_structured_approval_rules',
            'limitations': ['未发现候选不证明制度不存在冲突；本次扫描不修改问答、审批或发布结果。']}
