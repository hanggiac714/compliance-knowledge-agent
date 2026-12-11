from __future__ import annotations
from dataclasses import dataclass
from datetime import date
from typing import Any
import socket
from neo4j import Query
from .contracts import Clause
from .query_templates import EFFECTIVE_CLAUSES, SOURCE_EVIDENCE, DEPENDENCIES, RELATIONSHIP_PATHS, ALLOWED_READ_QUERIES
from .graph_store import ComplianceGraph, Evidence


@dataclass
class Neo4jConfig:
    uri: str
    username: str
    password: str
    database: str = "neo4j"


class Neo4jReadOnlyGraph(ComplianceGraph):
    """Read-only graph adapter; common condition logic is shared with local graph.

    Every business query obtains clauses linked to the effective version and source
    in Neo4j, rather than reading project JSON. Source locations come from persisted
    clause metadata and relationships are available separately for path inspection.
    """
    def __init__(self, driver: Any, database="neo4j", as_of: date | None = None, role: str | None = None):
        self.driver = driver
        self.database = database
        self.as_of = as_of
        self.role = role
        self._projection_guard=None

    def projection_guard(self):
        from .knowledge_store import managed_mode
        if not managed_mode():return None
        if self._projection_guard is None:
            from .projection_guard import ProjectionGuard
            self._projection_guard=ProjectionGuard(self.driver,self.database,self.as_of,self.role)
        return self._projection_guard

    def assert_current(self):
        guard=self.projection_guard()
        if guard:guard.assert_current()

    def _run(self, query, **params):
        if query not in ALLOWED_READ_QUERIES:
            raise PermissionError("query_template_not_allowed")
        if "limit" in params and (type(params["limit"]) is not int or not 1 <= params["limit"] <= 1000):
            raise ValueError("query_limit_out_of_range")
        from .execution import consume, check
        consume('tool_calls')
        guard=self.projection_guard()
        actual_query,actual_params=guard.query(query,params) if guard else (query,params)
        try:
            from .observability import span
            template={EFFECTIVE_CLAUSES:'effective',SOURCE_EVIDENCE:'source',DEPENDENCIES:'dependencies',RELATIONSHIP_PATHS:'relationships'}[query]
            with span('db.neo4j',template=template):
                with self.driver.session(database=self.database, default_access_mode="READ") as session:
                    rows = [dict(row) for row in session.run(Query(actual_query, timeout=10), **actual_params)]
                    check()
                    return guard.validate(query,params,rows) if guard else rows
        except ValueError as error:
            # Neo4j wraps DNS failures in ValueError. Preserve ordinary validation
            # failures while allowing the orchestrator's bounded transport retry.
            if isinstance(error.__cause__, socket.gaierror):
                raise ConnectionError('database_dns_unavailable') from error
            raise

    def _effective_clauses(self, matter=None, limit=1000):
        query = EFFECTIVE_CLAUSES
        rows = self._run(query, as_of=(self.as_of or date.today()).isoformat(), matter=matter, role=self.role, limit=limit)
        return [Clause.model_validate_json(row["data_json"]) for row in rows]

    def active_clauses(self):
        return self._effective_clauses()

    def clauses_for_matter(self,matter):
        return self._effective_clauses(matter)

    def find_clauses_by_matter(self, matter, limit=20):
        return [self.evidence_for_clause(c) for c in self._effective_clauses(matter, min(max(limit,1),100))]

    def find_by_matter(self, matter):
        return self.find_clauses_by_matter(matter)

    def evidence_for_clause(self, clause):
        rows = self._run(SOURCE_EVIDENCE,
                         id=clause.id, source_id=clause.source_id)
        if not rows:
            raise LookupError(f"Missing source for {clause.id}")
        row = rows[0]
        return Evidence(clause_id=clause.id, title=clause.title, text=clause.text,
                        source_id=clause.source_id, source_name=row["source_name"],
                        source_uri=row["source_uri"], page=clause.location.page if clause.location and clause.location.page else row.get("page"), version_id=clause.version_id,
                        line_start=clause.location.line_start if clause.location else None,
                        line_end=clause.location.line_end if clause.location else None,
                        original_uri=row.get('original_uri'),
                        original_location={key:getattr(clause.location,key) for key in ['page','paragraph','table','row'] if getattr(clause.location,key) is not None} if row.get('original_uri') and clause.location else None)

    def close(self):
        self.driver.close()

    def dependency_clauses(self,clause_ids):
        rows=self._run(DEPENDENCIES,ids=clause_ids,role=self.role,as_of=(self.as_of or date.today()).isoformat())
        return [Clause.model_validate_json(row['data_json']) for row in rows]

    def relationship_paths(self, clause_ids):
        if not clause_ids:
            return []
        rows = self._run(RELATIONSHIP_PATHS, ids=clause_ids, role=self.role, as_of=(self.as_of or date.today()).isoformat())
        return rows + [{"source":c.version_id,"relation":"HAS_CLAUSE","target":c.id,"clause_id":c.id}
                       for c in self.active_clauses() if c.id in clause_ids]
