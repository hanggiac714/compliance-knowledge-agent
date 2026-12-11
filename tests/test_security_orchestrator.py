import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from compliance_agent.graph_store import load_default_graph
from compliance_agent.qa_engine import ComplianceQA
from compliance_agent.orchestrator import ComplianceOrchestrator
from compliance_agent.security import ReadOnlyCypherValidator


def test_cypher_validator_rejects_writes_and_allows_read():
    validator = ReadOnlyCypherValidator()
    assert validator.validate("MATCH (c:Clause) RETURN c LIMIT 5").allowed
    assert not validator.validate("MATCH (c) SET c.x = 1 RETURN c").allowed
    assert not validator.validate("MATCH (c) RETURN c; DELETE c").allowed


def test_unknown_question_is_handed_off():
    state = ComplianceOrchestrator(ComplianceQA(load_default_graph())).run("海外并购项目需要哪条制度审批？")
    assert state.human_handoff
    assert "handoff" in state.events
