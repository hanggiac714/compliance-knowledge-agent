"""Offline parameterized importer. A complete dataset is one atomic transaction."""
from __future__ import annotations
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from .contracts import PolicyDataset, PolicyVersion
from .provenance import validate_provenance


CONSTRAINTS = [("Clause", "id"), ("SourceDocument", "id"), ("PolicyVersion", "id"),
               ("Policy", "id"), ("ProcessStep", "id"), ("BusinessMatter", "name"),
               ("Role", "name"), ("Material", "name"), ("Risk", "name"),
               ("ExceptionRule", "condition"), ("Precondition", "name"),
               ("Department", "name"), ("BusinessRole", "name"), ("ExceptionDecision", "id")]


def ensure_schema(session):
    for label, key in CONSTRAINTS:
        session.run(f"CREATE CONSTRAINT {label.lower()}_{key}_unique IF NOT EXISTS FOR (n:{label}) REQUIRE n.{key} IS UNIQUE").consume()


def write_dataset(tx, dataset: PolicyDataset, fail_after: int | None = None):
    # Serialize project-owned imports with governed release snapshot checks.
    # The lock's write is held until the same Neo4j transaction commits/rolls back.
    tx.run("MERGE (g:ComplianceWriteLock {id:'policy-catalogue'}) "
           "SET g.revision=coalesce(g.revision,0)+1 RETURN g.revision").consume()
    # Reject conflicting effective intervals even for an incremental upload.
    policies = sorted({v.policy_id for v in dataset.versions})
    existing = tx.run("MATCH (v:PolicyVersion) WHERE v.policy_id IN $policies "
        "RETURN v.id AS id, v.policy_id AS policy_id, v.effective_from AS effective_from, "
        "v.effective_until AS effective_until, v.status AS status", policies=policies)
    merged = {row["id"]: PolicyVersion(**dict(row)) for row in existing}
    merged.update({v.id:v for v in dataset.versions})
    PolicyDataset(documents=dataset.documents, versions=list(merged.values()), clauses=dataset.clauses)
    for doc in dataset.documents:
        props = doc.model_dump(exclude_none=True)
        props["page"] = doc.page
        tx.run("MERGE (d:SourceDocument {id:$id}) SET d += $props", id=doc.id, props=props).consume()
    for version in dataset.versions:
        props = version.model_dump(mode="json")
        tx.run("MERGE (p:Policy {id:$policy_id}) MERGE (v:PolicyVersion {id:$id}) "
               "SET v += $props MERGE (p)-[:HAS_VERSION]->(v)",
               policy_id=version.policy_id, id=version.id, props=props).consume()
    relations = [("BusinessMatter", "name", "APPLIES_TO", "applies_to"),
                 ("Role", "name", "REQUIRES_APPROVAL_BY", "approval_roles"),
                 ("Material", "name", "REQUIRES_MATERIAL", "required_materials"),
                 ("Risk", "name", "TRIGGERS_RISK", "risks"),
                 ("ExceptionRule", "condition", "HAS_EXCEPTION", "exceptions"),
                 ("Precondition", "name", "REQUIRES_PRECONDITION", "preconditions"),
                 ("Department", "name", "APPLICABLE_IN", "applicable_departments"),
                 ("BusinessRole", "name", "APPLICABLE_FOR", "applicable_business_roles")]
    for index, clause in enumerate(dataset.clauses, 1):
        props = {"id": clause.id, "title": clause.title, "text": clause.text,
                 "version_id": clause.version_id, "source_id": clause.source_id,
                 "data_json": clause.model_dump_json(), "allowed_roles": clause.allowed_roles}
        tx.run("MERGE (c:Clause {id:$id}) SET c += $props", id=clause.id, props=props).consume()
        tx.run("MATCH (c:Clause {id:$id})-[:HAS_STEP]->(s:ProcessStep) "
               "WHERE s.id STARTS WITH $prefix DETACH DELETE s",
               id=clause.id, prefix=clause.id + "#").consume()
        tx.run('MATCH (c:Clause {id:$id})-[:HAS_EXCEPTION_DECISION]->(e:ExceptionDecision) '
               'WHERE e.id STARTS WITH $prefix DETACH DELETE e',id=clause.id,prefix=clause.id+'#').consume()
        # Replace only importer-owned relation types on the exact imported clause.
        tx.run("MATCH (c:Clause {id:$id})-[r:APPLIES_TO|REQUIRES_APPROVAL_BY|REQUIRES_MATERIAL|TRIGGERS_RISK|HAS_EXCEPTION|REQUIRES_PRECONDITION|HAS_STEP|SUPPORTED_BY|DEPENDS_ON|APPLICABLE_IN|APPLICABLE_FOR|HAS_EXCEPTION_DECISION]->() DELETE r", id=clause.id).consume()
        tx.run("MATCH (v:PolicyVersion)-[r:HAS_CLAUSE]->(c:Clause {id:$id}) DELETE r", id=clause.id).consume()
        tx.run("MATCH (c:Clause {id:$id}), (v:PolicyVersion {id:$version}), (d:SourceDocument {id:$source}) "
               "MERGE (v)-[:HAS_CLAUSE]->(c) MERGE (c)-[:SUPPORTED_BY]->(d)",
               id=clause.id, version=clause.version_id, source=clause.source_id).consume()
        for label, key, relation, field in relations:
            for position, value in enumerate(getattr(clause, field), 1):
                tx.run(f"MATCH (c:Clause {{id:$id}}) MERGE (n:{label} {{{key}:$value}}) "
                       f"MERGE (c)-[r:{relation}]->(n) SET r.position=$position",
                       id=clause.id, value=value, position=position).consume()
        for step in clause.approval_steps:
            tx.run("MATCH (c:Clause {id:$id}), (r:Role {name:$role}) "
                   "MERGE (s:ProcessStep {id:$step_id}) SET s.order=$order, s.name=$role "
                   "MERGE (c)-[:HAS_STEP]->(s) MERGE (s)-[:OWNED_BY]->(r)",
                   id=clause.id, role=step.role, step_id=f"{clause.id}#{step.order}", order=step.order).consume()
        for rule in clause.exception_rules:
            tx.run('MATCH (c:Clause {id:$id}) MERGE (e:ExceptionDecision {id:$rule_id}) '
                   'SET e.condition=$condition,e.effect=$effect,e.data_json=$data '
                   'MERGE (c)-[:HAS_EXCEPTION_DECISION]->(e)',id=clause.id,rule_id=rule.id,
                   condition=rule.condition,effect=rule.effect,data=rule.model_dump_json()).consume()
        if fail_after is not None and index == fail_after:
            raise RuntimeError("controlled_import_failure")
    # All target clauses must exist before linking. Missing references roll back the batch.
    for clause in dataset.clauses:
        for dependency in clause.dependencies:
            row = tx.run("MATCH (c:Clause {id:$source}), (target:Clause {id:$target}) "
                         "MERGE (c)-[:DEPENDS_ON]->(target) RETURN target.id AS id",
                         source=clause.id,target=dependency).single()
            if row is None:
                raise ValueError('unknown_dependency_target')
    return {"documents": len(dataset.documents), "versions": len(dataset.versions), "clauses": len(dataset.clauses)}


def import_dataset(driver, dataset: PolicyDataset, root: Path, database="neo4j", fail_after=None):
    digest = hashlib.sha256(dataset.model_dump_json().encode()).hexdigest()
    event = {"at": datetime.now(timezone.utc).isoformat(), "dataset_sha256": digest,
             "database": database, "clause_ids": [c.id for c in dataset.clauses]}
    audit = root / "reports/import-events.jsonl"
    audit.parent.mkdir(parents=True, exist_ok=True)
    try:
        errors = validate_provenance(dataset, root)
        if errors:
            raise ValueError("provenance_invalid: " + "; ".join(errors))
        with driver.session(database=database) as session:
            ensure_schema(session)
            counts = session.execute_write(write_dataset, dataset, fail_after)
        result = {"status": "committed", "dataset_sha256": digest, **counts}
        event.update(result)
        return result
    except Exception as exc:
        event.update(status="failed", error_type=type(exc).__name__)
        raise
    finally:
        # Record metadata only; never connection credentials or raw service errors.
        with audit.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
