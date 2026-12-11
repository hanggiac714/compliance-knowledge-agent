"""Admin-only bounded full projection reconciliation, including hidden clauses."""
from .contracts import Clause,PolicyVersion,SourceDocument
from .knowledge_store import ProjectionUnavailable
from .knowledge_projection import assert_marker
from .projection_guard import ProjectionGuard
from .graph_store import ComplianceGraph
from .query_templates import RELATIONSHIP_PATHS
import time
from neo4j import Query


def reconcile(store,driver,database):
    snapshot=store.current();dataset=snapshot['parsed']
    dates={v.effective_from for v in dataset.versions}|{v.effective_until for v in dataset.versions if v.effective_until}
    if len(dates)>32 or len(dataset.clauses)>500 or len(dataset.documents)>1000 or len(dataset.versions)>1000:
        raise ValueError('reconciliation_budget_exceeded')
    groups=sum((len(ComplianceGraph(dataset,day,'admin').active_clauses())+19)//20 for day in dates)
    if groups>100:raise ValueError('reconciliation_query_budget_exceeded')
    deadline=time.monotonic()+30
    assert_marker(driver,database,snapshot)
    expected={c.id:c for c in dataset.clauses}
    with driver.session(database=database,default_access_mode='READ') as session:
        clauses=[Clause.model_validate_json(row['data']) for row in session.run(
            'MATCH (c:Clause) WHERE c.projection_revision=$revision RETURN c.data_json AS data LIMIT 1001',revision=snapshot['revision'])]
        documents=[SourceDocument.model_validate(dict(row['data'])) for row in session.run(
            'MATCH (d:SourceDocument) WHERE d.id IN $ids RETURN properties(d) AS data LIMIT 1001',ids=[d.id for d in dataset.documents])]
        versions=[PolicyVersion.model_validate(dict(row['data'])) for row in session.run(
            'MATCH (v:PolicyVersion) WHERE v.id IN $ids RETURN properties(v) AS data LIMIT 1001',ids=[v.id for v in dataset.versions])]
    checks=dict(clauses={c.id:c for c in clauses}==expected and len(clauses)==len(expected),
        sources={d.id:d for d in documents}=={d.id:d for d in dataset.documents},
        versions={v.id:v for v in versions}=={v.id:v for v in dataset.versions})
    # Exercise all supported relation types in bounded groups at every version's
    # effective date. Dates/roles used here are admin-only, never returned as facts.
    for as_of in sorted(dates):
        guard=ProjectionGuard(driver,database,as_of,'admin',store)
        ids=list(guard.visible)
        for offset in range(0,len(ids),20):
            params=dict(ids=ids[offset:offset+20],role='admin',as_of=as_of.isoformat())
            query,actual_params=guard.query(RELATIONSHIP_PATHS,params)
            with driver.session(database=database,default_access_mode='READ') as session:
                if time.monotonic()>deadline:raise ProjectionUnavailable('reconciliation_deadline_exceeded')
                rows=[dict(row) for row in session.run(Query(query,timeout=10),**actual_params)]
            try:guard.validate(RELATIONSHIP_PATHS,params,rows)
            except ProjectionUnavailable:checks['relations']=False;break
        if checks.get('relations') is False:break
    checks.setdefault('relations',True)
    current=store.current()
    checks['stable_revision']=(current['revision'],current['digest'])==(snapshot['revision'],snapshot['digest'])
    assert_marker(driver,database,current)
    return dict(consistent=all(checks.values()),checks=checks,revision=snapshot['revision'],digest=snapshot['digest'],
                clauses_checked=len(expected),scope='Bounded admin-only snapshot/node/property/relation reconciliation; no cross-store ACID claim')
