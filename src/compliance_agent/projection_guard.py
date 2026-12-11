"""Validate Neo4j results against one immutable, role/date-scoped fact snapshot."""
from collections import Counter
from .graph_store import ComplianceGraph
from .knowledge_store import runtime_store,ProjectionUnavailable
from .knowledge_projection import assert_marker
from .query_templates import EFFECTIVE_CLAUSES,SOURCE_EVIDENCE,DEPENDENCIES,RELATIONSHIP_PATHS

PREFIX="MATCH (projection:ComplianceProjection {id:'catalogue',revision:$projection_revision,digest:$snapshot_digest}) WITH projection "
MANAGED_QUERIES={
    EFFECTIVE_CLAUSES:PREFIX+EFFECTIVE_CLAUSES.replace('WHERE v.status', 'WHERE c.projection_revision=$projection_revision AND v.status',1),
    SOURCE_EVIDENCE:PREFIX+SOURCE_EVIDENCE.replace(' RETURN ', ' WHERE c.projection_revision=$projection_revision RETURN ',1),
    DEPENDENCIES:PREFIX+DEPENDENCIES.replace('WHERE c.id IN $ids','WHERE c.projection_revision=$projection_revision AND target.projection_revision=$projection_revision AND c.id IN $ids',1),
    RELATIONSHIP_PATHS:PREFIX+RELATIONSHIP_PATHS.replace('WHERE c.id IN $ids','WHERE c.projection_revision=$projection_revision AND c.id IN $ids',1)
        .replace("type(r) <> 'DEPENDS_ON' OR EXISTS", "type(r) <> 'DEPENDS_ON' OR (n.projection_revision=$projection_revision AND EXISTS")
        .replace("$role IN n.allowed_roles)\n              })", "$role IN n.allowed_roles)\n              }))"),
}


class ProjectionGuard:
    def __init__(self,driver,database,as_of,role,store=None):
        self.driver=driver;self.database=database;self.store=store or runtime_store()
        self.snapshot=self.store.current()
        if len(self.snapshot['parsed'].clauses)>500:raise ProjectionUnavailable('formal_snapshot_budget_exceeded')
        self.graph=ComplianceGraph(self.snapshot['parsed'],as_of,role)
        self.visible={clause.id:clause for clause in self.graph.active_clauses()}

    def assert_current(self):
        current=self.store.current()
        if (current['revision'],current['digest'])!=(self.snapshot['revision'],self.snapshot['digest']):
            raise ProjectionUnavailable('knowledge_changed_retry_request')
        assert_marker(self.driver,self.database,current)

    def query(self,query,params):
        self.assert_current()
        return MANAGED_QUERIES[query],params|dict(projection_revision=self.snapshot['revision'],snapshot_digest=self.snapshot['digest'])

    def validate(self,query,params,rows):
        if query==EFFECTIVE_CLAUSES:
            expected=[c for c in self.visible.values() if params.get('matter') is None or params['matter'] in c.applies_to]
            expected=sorted(expected,key=lambda c:c.model_dump_json())[:params['limit']]
            self._clauses(expected,rows)
        elif query==DEPENDENCIES:
            expected=self.graph.dependency_clauses(params['ids'])
            if len(expected)>100:raise ProjectionUnavailable('dependency_projection_budget_exceeded')
            self._clauses(expected,rows)
        elif query==SOURCE_EVIDENCE:
            clause=self.visible.get(params['id'])
            if clause is None or clause.source_id!=params['source_id']:raise ProjectionUnavailable('source_not_in_visible_snapshot')
            source=self.graph._source_by_id[clause.source_id]
            expected=dict(source_name=source.name,source_uri=source.uri,page=source.page,original_uri=source.original_uri)
            if rows!=[expected]:raise ProjectionUnavailable('source_projection_drift')
        elif query==RELATIONSHIP_PATHS:
            expected=[]
            fields=[('applies_to','APPLIES_TO'),('approval_roles','REQUIRES_APPROVAL_BY'),('required_materials','REQUIRES_MATERIAL'),
                ('risks','TRIGGERS_RISK'),('exceptions','HAS_EXCEPTION'),('preconditions','REQUIRES_PRECONDITION'),
                ('applicable_departments','APPLICABLE_IN'),('applicable_business_roles','APPLICABLE_FOR')]
            for identity in params['ids']:
                clause=self.visible.get(identity)
                if clause is None:continue
                for field,relation in fields:
                    for position,value in enumerate(getattr(clause,field),1):expected.append((identity,relation,value,identity,position))
                expected.append((identity,'SUPPORTED_BY',self.graph._source_by_id[clause.source_id].name,identity,None))
                for step in clause.approval_steps:expected.append((identity,'HAS_STEP',step.role,identity,None))
                for rule in clause.exception_rules:expected.append((identity,'HAS_EXCEPTION_DECISION',rule.condition,identity,None))
                for target in clause.dependencies:
                    if target in self.visible:expected.append((identity,'DEPENDS_ON',target,identity,None))
            actual=[tuple(row.get(key) for key in ['source','relation','target','clause_id','position']) for row in rows]
            if len(expected)>1000 or Counter(actual)!=Counter(expected):raise ProjectionUnavailable('relationship_projection_drift')
        self.assert_current()
        return rows

    @staticmethod
    def _clauses(expected,rows):
        from .contracts import Clause
        actual=[Clause.model_validate_json(row['data_json']) for row in rows]
        if len(actual)!=len({c.id for c in actual}) or {c.id:c for c in actual}!={c.id:c for c in expected}:
            raise ProjectionUnavailable('clause_projection_drift')
