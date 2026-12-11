from __future__ import annotations

import os
from .graph_store import load_default_graph
from .neo4j_adapter import Neo4jReadOnlyGraph
from .settings import load_project_env, neo4j_driver, neo4j_database


def build_graph(as_of=None, role=None):
    load_project_env()
    backend = os.getenv("COMPLIANCE_GRAPH_BACKEND", "local").lower()
    if backend != "neo4j":
        from .knowledge_store import managed_mode,ProjectionUnavailable
        if managed_mode():raise ProjectionUnavailable('managed_knowledge_requires_projected_graph')
        graph = load_default_graph()
        graph.as_of, graph.role = as_of, role
        return graph
    return Neo4jReadOnlyGraph(neo4j_driver(), neo4j_database(), as_of=as_of, role=role)
