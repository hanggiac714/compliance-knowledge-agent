import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from compliance_agent.cypher_export import export_cypher
from compliance_agent.graph_store import load_default_graph


def test_export_is_idempotent_and_readable():
    text = export_cypher(load_default_graph().dataset)
    assert "MERGE (c:Clause {id: 'CLAUSE-PROC-001'})" in text
    assert "DETACH DELETE" not in text.upper()
    assert "SUPPORTED_BY" in text
