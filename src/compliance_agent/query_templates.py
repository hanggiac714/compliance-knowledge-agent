"""Exact server-owned templates; user/model Cypher is never executable."""

EFFECTIVE_CLAUSES = """
        MATCH (v:PolicyVersion)-[:HAS_CLAUSE]->(c:Clause)-[:SUPPORTED_BY]->(:SourceDocument)
        WHERE v.status <> 'draft' AND v.effective_from <= $as_of
          AND (v.effective_until IS NULL OR $as_of < v.effective_until)
          AND ($matter IS NULL OR EXISTS {
            MATCH (c)-[:APPLIES_TO]->(:BusinessMatter {name:$matter})
          })
          AND ($role IS NULL OR $role = 'admin' OR $role IN c.allowed_roles)
        RETURN DISTINCT c.data_json AS data_json ORDER BY data_json LIMIT $limit
        """

SOURCE_EVIDENCE = """MATCH (c:Clause {id:$id})-[:SUPPORTED_BY]->(d:SourceDocument {id:$source_id}) RETURN d.name AS source_name, d.uri AS source_uri, d.page AS page, d.original_uri AS original_uri LIMIT 1"""

DEPENDENCIES = """
            MATCH (a:PolicyVersion)-[:HAS_CLAUSE]->(c:Clause)-[:DEPENDS_ON]->(target:Clause)<-[:HAS_CLAUSE]-(b:PolicyVersion)
            MATCH (target)-[:SUPPORTED_BY]->(:SourceDocument)
            WHERE c.id IN $ids AND all(v IN [a,b] WHERE v.status <> 'draft'
              AND v.effective_from <= $as_of AND (v.effective_until IS NULL OR $as_of < v.effective_until))
              AND ($role IS NULL OR $role='admin' OR ($role IN c.allowed_roles AND $role IN target.allowed_roles))
            RETURN DISTINCT target.data_json AS data_json LIMIT 100
        """

RELATIONSHIP_PATHS = """
            MATCH (v:PolicyVersion)-[:HAS_CLAUSE]->(c:Clause)-[r]->(n)
            WHERE c.id IN $ids AND v.status <> 'draft' AND v.effective_from <= $as_of
              AND (v.effective_until IS NULL OR $as_of < v.effective_until)
              AND ($role IS NULL OR $role = 'admin' OR $role IN c.allowed_roles)
              AND type(r) IN ['APPLIES_TO','REQUIRES_APPROVAL_BY','REQUIRES_MATERIAL',
                'TRIGGERS_RISK','HAS_EXCEPTION','SUPPORTED_BY','REQUIRES_PRECONDITION','HAS_STEP','DEPENDS_ON',
                'APPLICABLE_IN','APPLICABLE_FOR','HAS_EXCEPTION_DECISION']
              AND (type(r) <> 'DEPENDS_ON' OR EXISTS {
                MATCH (nv:PolicyVersion)-[:HAS_CLAUSE]->(n)
                WHERE nv.status <> 'draft' AND nv.effective_from <= $as_of
                  AND (nv.effective_until IS NULL OR $as_of < nv.effective_until)
                  AND ($role IS NULL OR $role='admin' OR $role IN n.allowed_roles)
              })
            RETURN c.id AS source, type(r) AS relation,
              coalesce(n.condition,n.name,n.id) AS target, c.id AS clause_id,
              r.position AS position
            ORDER BY source,relation,position,target LIMIT 1000
        """

ALLOWED_READ_QUERIES = frozenset([EFFECTIVE_CLAUSES, SOURCE_EVIDENCE, DEPENDENCIES, RELATIONSHIP_PATHS])
