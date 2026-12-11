"""Immutable pre-publication evidence packages; creation never publishes policy."""
from datetime import datetime, timezone, date
import json
from pathlib import Path
import sqlite3
from .relational import connect as state_connect, begin_write, require_schema, database_errors
from .contracts import PolicyDataset
from .governance import (visible_catalogue, clause_digest, digest, impact_analysis,
                         conflict_candidates, ImpactRequest, ConflictScanRequest)
from .graph_store import Evidence
from .ingestion import sha
from .provenance import validate_provenance


class SnapshotGraph:
    """Frozen in-memory view of one catalogue read plus proposed clauses."""
    def __init__(self, clauses, evidence):
        self.clauses = clauses
        self.evidence = evidence

    def active_clauses(self):
        return list(self.clauses.values())

    def evidence_for_clause(self, clause):
        return self.evidence[clause.id]


def approved_dataset(item, root):
    if item['state'] not in {'approved', 'publish_failed'} or not item.get('reviewer'):
        raise ValueError('approved_unpublished_job_required')
    if not item.get('approved') or sha(item['approved']) != item.get('review_digest'):
        raise ValueError('approved_snapshot_modified')
    dataset = PolicyDataset.model_validate(item['approved'])
    if validate_provenance(dataset, root):
        raise ValueError('approved_source_changed')
    return dataset


def build_review_package(item, graph, root, as_of, actor):
    """Admin-only callers supply the full role-visible graph at proposal date.

    Changes to the catalogue after this read are detected by package verification;
    a publication transaction must recheck it before using an approval.
    """
    dataset = approved_dataset(item, root)
    versions = {v.id: v for v in dataset.versions}
    for clause in dataset.clauses:
        version = versions[clause.version_id]
        if version.status == 'draft' or not (version.effective_from <= as_of and (
                version.effective_until is None or as_of < version.effective_until)):
            raise ValueError('proposal_not_effective_on_review_date')
    current = visible_catalogue(graph)
    evidence = {identity: graph.evidence_for_clause(c) for identity, c in current.items()}
    prior_graph = SnapshotGraph(current, dict(evidence))
    proposed = dict(current)
    before_impacts = []
    draft_ids = {c.id for c in dataset.clauses}
    for clause in dataset.clauses:
        if clause.id in current:
            before_impacts.append(impact_analysis(prior_graph, ImpactRequest(
                clause_id=clause.id, as_of=as_of, max_depth=8, max_results=100)))
        proposed[clause.id] = clause
        source = next(doc for doc in dataset.documents if doc.id == clause.source_id)
        evidence[clause.id] = Evidence(clause_id=clause.id, title=clause.title, text=clause.text,
            source_id=source.id, source_name=source.name, source_uri=source.uri, page=source.page,
            version_id=clause.version_id, line_start=clause.location.line_start if clause.location else None,
            line_end=clause.location.line_end if clause.location else None)
    missing = sorted({target for c in dataset.clauses for target in c.dependencies if target not in proposed})
    if missing:
        raise ValueError('proposal_dependency_not_effective_or_missing')
    projected = SnapshotGraph(proposed, evidence)
    impacts = [impact_analysis(projected, ImpactRequest(clause_id=identity, as_of=as_of,
               max_depth=8, max_results=100)) for identity in sorted(draft_ids)]
    conflicts = conflict_candidates(projected, ConflictScanRequest(as_of=as_of,
                                    max_pairs=10000, max_candidates=100))
    # Include only candidates involving this proposal, not unrelated catalogue issues.
    conflicts['candidates'] = [candidate for candidate in conflicts['candidates']
                              if draft_ids & set(candidate['clause_fingerprints'])]
    complete = conflicts['complete'] and all(x['complete'] for x in [*before_impacts, *impacts])
    package = {'schema_version': 1, 'job_id': item['id'], 'as_of': str(as_of),
               'approved_digest': item['review_digest'],
               'reviewer': item['reviewer'], 'proposal': dataset.model_dump(mode='json'),
               'catalogue_fingerprints': {identity: clause_digest(c) for identity, c in current.items()},
               'before_impacts': before_impacts, 'proposed_impacts': impacts,
               'conflicts': conflicts, 'complete': complete,
               'review_status': 'ready_for_human_review' if complete else 'incomplete_analysis',
               'limitations': ['仅覆盖分析日期的已入库有效条款，不代表其他日期或隐含业务关系。',
                               '新ID版本的语义替代关系不自动推断，审批差异需人工核对。',
                               '本审核包不构成发布许可；发布前仍须重新核对快照和独立审批。']}
    return {'id': digest(package), 'payload': package, 'created_by': actor,
            'created_at': datetime.now(timezone.utc).isoformat()}


class ReviewPackageStore:
    def __init__(self, path, *, backend="sqlite"):
        self.path = Path(path)
        self.backend=backend
        if backend=="postgres":
            require_schema(self.path)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS publication_packages '
                         '(id TEXT PRIMARY KEY,payload TEXT NOT NULL,created_by TEXT NOT NULL,created_at TEXT NOT NULL)')

    def connect(self):
        return state_connect(self.path,self.backend)

    def put(self, package):
        with self.connect() as conn:
            conn.execute('INSERT INTO publication_packages VALUES (?,?,?,?) ON CONFLICT(id) DO NOTHING',
                         (package['id'], json.dumps(package['payload'], ensure_ascii=False, sort_keys=True),
                          package['created_by'], package['created_at']))
        return self.get(package['id'])

    def get(self, identity):
        with self.connect() as conn:
            row = conn.execute('SELECT id,payload,created_by,created_at FROM publication_packages WHERE id=?',
                               (identity,)).fetchone()
        if row is None:
            raise KeyError('package_not_found')
        payload = json.loads(row[1])
        if digest(payload) != identity:
            raise ValueError('package_integrity_failed')
        return {'id': row[0], 'payload': payload, 'created_by': row[2], 'created_at': row[3]}

    def verify(self, identity, item, graph, root):
        package = self.get(identity)
        approved_dataset(item, root)
        payload = package['payload']
        if (payload['job_id'] != item['id'] or payload['approved_digest'] != item['review_digest']
                or payload['reviewer'] != item['reviewer']):
            raise ValueError('package_proposal_changed')
        if graph.as_of != date.fromisoformat(payload['as_of']):
            raise ValueError('package_review_date_changed')
        current = {identity: clause_digest(c) for identity, c in visible_catalogue(graph).items()}
        if current != payload['catalogue_fingerprints']:
            raise ValueError('package_catalogue_changed_rebuild_required')
        return package
