from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph
from compliance_agent.contracts import Clause


class FakeSession:
    def __init__(self): self.calls = []
    def __enter__(self): return self
    def __exit__(self, *_): pass
    def run(self, query, **params):
        self.calls.append((query, params))
        if "data_json" in str(query):
            clause = Clause(id="C1", version_id="V1", source_id="D1", title="T", text="X")
            return [{"data_json": clause.model_dump_json()}]
        return [{"source_name":"Doc", "source_uri":"u", "page":1}]


class FakeDriver:
    def __init__(self): self.session_obj = FakeSession()
    def session(self, **kwargs): return self.session_obj
    def close(self): pass


def test_neo4j_adapter_parameterizes_matter_and_caps_limit():
    driver = FakeDriver()
    malicious = "采购'}) DELETE n //"
    result = Neo4jReadOnlyGraph(driver).find_clauses_by_matter(malicious, limit=1000)
    assert result[0].clause_id == "C1"
    query, params = driver.session_obj.calls[0]
    assert params["matter"] == malicious
    assert params["limit"] == 100
    assert malicious not in str(query)
    assert query.timeout == 10


def test_runtime_rejects_unregistered_reads_and_procedures_before_driver():
    import pytest
    driver=FakeDriver()
    graph=Neo4jReadOnlyGraph(driver)
    for query in ['RETURN 1','CALL dbms.components() YIELD name RETURN name',
                  'MATCH (n) RETURN n LIMIT 10','MATCH (n) DETACH DELETE n']:
        with pytest.raises(PermissionError):graph._run(query)
    assert not driver.session_obj.calls


def test_runtime_rejects_invalid_query_limit_before_driver():
    import pytest
    from compliance_agent.query_templates import EFFECTIVE_CLAUSES
    driver=FakeDriver()
    for limit in [0,1001,True,'20']:
        with pytest.raises(ValueError):Neo4jReadOnlyGraph(driver)._run(EFFECTIVE_CLAUSES,limit=limit)
    assert not driver.session_obj.calls


def test_dns_failure_retries_three_times_but_plain_value_error_does_not():
    import socket
    from compliance_agent.qa_engine import ComplianceQA
    from compliance_agent.orchestrator import ComplianceOrchestrator

    class FailingSession(FakeSession):
        def __init__(self, dns):
            super().__init__()
            self.dns = dns

        def run(self, query, **params):
            self.calls.append(query)
            if self.dns:
                raise ValueError('Cannot resolve address') from socket.gaierror(-2, 'unknown host')
            raise ValueError('invalid database input')

    for dns, attempts in [(True, 3), (False, 1)]:
        driver = FakeDriver()
        driver.session_obj = FailingSession(dns)
        state = ComplianceOrchestrator(ComplianceQA(Neo4jReadOnlyGraph(driver))).run('采购谁审批？')
        assert len(driver.session_obj.calls) == attempts
        assert state.events.count('query_failed') == attempts
        assert state.human_handoff and not state.result.evidence
