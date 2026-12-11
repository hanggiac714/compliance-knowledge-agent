from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class CypherCheck:
    allowed: bool
    normalized: str
    reason: str


class ReadOnlyCypherValidator:
    """阻止在线问答路径执行写入、删除和多语句 Cypher。"""

    forbidden = re.compile(r"\b(CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|LOAD\s+CSV|CALL\s+apoc\.periodic)\b", re.I)

    def validate(self, query: str) -> CypherCheck:
        normalized = " ".join(query.strip().split())
        if not normalized:
            return CypherCheck(False, normalized, "empty_query")
        if ";" in normalized.rstrip(";"):
            return CypherCheck(False, normalized, "multiple_statements")
        if self.forbidden.search(normalized):
            return CypherCheck(False, normalized, "write_or_destructive_clause")
        if re.search(r'//|/\*|\*/|\b(CALL|UNION|PROFILE|EXPLAIN|USE)\b',normalized,re.I):
            return CypherCheck(False,normalized,'unsupported_query_construct')
        if not re.match(r"^(MATCH|OPTIONAL\s+MATCH|WITH|UNWIND|RETURN|EXPLAIN)\b", normalized, re.I):
            return CypherCheck(False, normalized, "query_must_be_read_only")
        if not re.search(r"\bRETURN\b", normalized, re.I) and not re.match(r"^EXPLAIN\b", normalized, re.I):
            return CypherCheck(False, normalized, "missing_return")
        if not re.search(r'\bLIMIT\s+(\$limit|[1-9][0-9]{0,2}|1000)\s*;?$',normalized,re.I):
            return CypherCheck(False,normalized,'bounded_limit_required')
        return CypherCheck(True, normalized, "ok")
