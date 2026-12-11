"""Graph-transaction catalogue recheck + write + durable release receipt."""
import json
from .contracts import Clause, PolicyDataset
from .governance import clause_digest
from .neo4j_importer import write_dataset, ensure_schema
from .query_templates import EFFECTIVE_CLAUSES
from .provenance import validate_provenance


def lookup_receipt(driver, database, identity):
    with driver.session(database=database, default_access_mode='READ') as session:
        row = session.run('MATCH (r:CompliancePublication {id:$id}) RETURN r.receipt AS receipt', id=identity).single()
        return json.loads(row['receipt']) if row else None


def commit_package(tx, package, fail_after=None):
    identity, payload = package['id'], package['payload']
    tx.run("MERGE (g:ComplianceWriteLock {id:'policy-catalogue'}) "
           "SET g.revision=coalesce(g.revision,0)+1 RETURN g.revision").consume()
    prior = tx.run('MATCH (r:CompliancePublication {id:$id}) RETURN r.receipt AS receipt', id=identity).single()
    if prior:
        return json.loads(prior['receipt'])
    revoked = tx.run('MATCH (r:CompliancePublicationRevocation {id:$id}) RETURN r.id AS id', id=identity).single()
    if revoked:
        raise ValueError('publication_workflow_revoked')
    rows = list(tx.run(EFFECTIVE_CLAUSES, as_of=payload['as_of'], matter=None, role='admin', limit=1000))
    if len(rows) > 500:
        raise ValueError('publication_catalogue_budget_exceeded')
    current = {c.id: clause_digest(c) for c in (Clause.model_validate_json(r['data_json']) for r in rows)}
    if current != payload['catalogue_fingerprints']:
        raise ValueError('publication_catalogue_changed_rebuild_required')
    counts = write_dataset(tx, PolicyDataset.model_validate(payload['proposal']), fail_after)
    receipt = {'status': 'committed', 'publication_id': identity,
               'approved_digest': payload['approved_digest'], **counts}
    tx.run('CREATE (r:CompliancePublication {id:$id,receipt:$receipt})',
           id=identity, receipt=json.dumps(receipt)).consume()
    return receipt


def revoke_publication(driver, database, identity):
    def revoke(tx):
        tx.run("MERGE (g:ComplianceWriteLock {id:'policy-catalogue'}) "
               "SET g.revision=coalesce(g.revision,0)+1 RETURN g.revision").consume()
        if tx.run('MATCH (r:CompliancePublication {id:$id}) RETURN r.id AS id', id=identity).single():
            raise ValueError('already_committed_recover_receipt_instead')
        tx.run('MERGE (r:CompliancePublicationRevocation {id:$id})', id=identity).consume()
    with driver.session(database=database) as session:
        session.execute_write(revoke)


def publish_package(driver, database, package, root, fail_after=None):
    dataset = PolicyDataset.model_validate(package['payload']['proposal'])
    if validate_provenance(dataset, root):
        raise ValueError('publication_source_changed')
    with driver.session(database=database) as session:
        ensure_schema(session)
        session.run('CREATE CONSTRAINT compliance_publication_id IF NOT EXISTS '
                    'FOR (r:CompliancePublication) REQUIRE r.id IS UNIQUE').consume()
        return session.execute_write(commit_package, package, fail_after)
