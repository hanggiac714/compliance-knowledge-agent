"""Neo4j is a monotonic, rebuildable projection of relational knowledge facts."""
from threading import Event,Thread
from .neo4j_importer import write_dataset,ensure_schema
from .knowledge_store import checksum,ProjectionUnavailable


MARKER_QUERY="MATCH (p:ComplianceProjection {id:'catalogue'}) RETURN p.revision AS revision,p.digest AS digest"


def project_snapshot(tx,snapshot,*,fail_after=None):
    tx.run("MERGE (g:ComplianceWriteLock {id:'policy-catalogue'}) SET g.revision=coalesce(g.revision,0)+1 RETURN g.revision").consume()
    prior=tx.run(MARKER_QUERY).single()
    if prior and prior['revision']>snapshot['revision']:
        return {'state':'superseded','revision':prior['revision']}
    if (prior and prior['revision']==snapshot['revision'] and prior['digest']==snapshot['digest']
            and not snapshot.get('force_rebuild')):
        return {'state':'projected','revision':snapshot['revision'],'idempotent':True}
    if checksum(snapshot['dataset'])!=snapshot['digest']:raise ValueError('projection_snapshot_integrity_failed')
    dataset=snapshot['parsed']
    # Retain historical nodes; only the tagged current snapshot is queryable.
    tx.run('MATCH (v:PolicyVersion) WHERE NOT v.id IN $ids SET v.status=\'draft\'',ids=[v.id for v in dataset.versions]).consume()
    tx.run('MATCH (c:Clause) SET c.projection_revision=0').consume()
    counts=write_dataset(tx,dataset,fail_after)
    tx.run('MATCH (c:Clause) WHERE c.id IN $ids SET c.projection_revision=$revision',ids=[c.id for c in dataset.clauses],revision=snapshot['revision']).consume()
    tx.run("MERGE (p:ComplianceProjection {id:'catalogue'}) SET p.revision=$revision,p.digest=$digest",revision=snapshot['revision'],digest=snapshot['digest']).consume()
    return dict(state='projected',revision=snapshot['revision'],**counts)


def apply_snapshot(driver,database,snapshot,*,fail_after=None):
    from .observability import span
    with span('db.neo4j',template='projection_write',revision=snapshot['revision']):
        with driver.session(database=database) as session:
            ensure_schema(session)
            session.run('CREATE CONSTRAINT compliance_projection_id IF NOT EXISTS FOR (p:ComplianceProjection) REQUIRE p.id IS UNIQUE').consume()
            return session.execute_write(project_snapshot,snapshot,fail_after=fail_after)


def process_projection(store,driver,database,*,fault_after_graph_commit=False,fail_after=None):
    snapshot=store.claim()
    if snapshot is None:return {'state':'idle'}
    from .observability import task_span
    with task_span('projection',str(snapshot['revision']),revision=snapshot['revision']):
        stop=Event()
        def heartbeat():
            while not stop.wait(5):
                try:
                    if not store.renew(snapshot['revision'],snapshot['lease']):return
                except Exception:return
        thread=Thread(target=heartbeat,daemon=True);thread.start()
        try:
            result=apply_snapshot(driver,database,snapshot,fail_after=fail_after)
            if result['revision']!=snapshot['revision']:raise ProjectionUnavailable('graph_ahead_requires_reconciliation')
            if fault_after_graph_commit:raise RuntimeError('injected_acknowledgement_loss')
        except Exception as error:
            store.complete(snapshot['revision'],snapshot['lease'],type(error).__name__)
            return {'state':'failed','error_type':type(error).__name__,'revision':snapshot['revision']}
        finally:stop.set();thread.join(timeout=1)
        store.complete(snapshot['revision'],snapshot['lease'])
        return result


def assert_marker(driver,database,snapshot):
    if snapshot['projected_revision']!=snapshot['revision']:raise ProjectionUnavailable('knowledge_projection_pending')
    from .observability import span
    with span('db.neo4j',template='projection_marker',revision=snapshot['revision']):
        with driver.session(database=database,default_access_mode='READ') as session:
            marker=session.run(MARKER_QUERY).single()
    if marker is None or (marker['revision'],marker['digest'])!=(snapshot['revision'],snapshot['digest']):
        raise ProjectionUnavailable('knowledge_projection_revision_mismatch')
