"""Real Neo4j acceptance: idempotency, rollback, dates, exact monetary boundaries."""
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from compliance_agent.graph_store import load_default_graph, ComplianceGraph
from compliance_agent.neo4j_importer import import_dataset
from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph
from compliance_agent.settings import neo4j_driver, neo4j_database


def counts(driver, db):
    with driver.session(database=db) as session:
        return session.run("MATCH (n) WITH count(n) AS nodes MATCH ()-[r]->() RETURN nodes,count(r) AS relations").single().data()


def main():
    dataset = load_default_graph().dataset
    driver, database = neo4j_driver(), neo4j_database()
    checks = []
    try:
        import_dataset(driver, dataset, ROOT, database)
        before = counts(driver, database)
        import_dataset(driver, dataset, ROOT, database)
        after = counts(driver, database)
        assert before == after, (before, after)
        checks.append(dict(name="idempotent_import", passed=True, counts=after))
        changed = dataset.model_copy(deep=True)
        changed.clauses[0].title = "ROLLBACK_PROBE_TITLE"
        try:
            import_dataset(driver, changed, ROOT, database, fail_after=1)
        except RuntimeError as exc:
            assert str(exc) == "controlled_import_failure"
        else:
            raise AssertionError("Failure injection did not fail")
        with driver.session(database=database) as session:
            title = session.run("MATCH (c:Clause {id:$id}) RETURN c.title AS title", id=dataset.clauses[0].id).single()["title"]
        assert title == dataset.clauses[0].title, title
        assert counts(driver, database) == after
        checks.append(dict(name="atomic_rollback", passed=True))
        cases = []
        for as_of in [date(2024,12,31),date(2025,12,31),date(2026,1,1),date(2026,11,14)]:
            local = ComplianceGraph(dataset, as_of)
            remote = Neo4jReadOnlyGraph(driver, database, as_of)
            for amount in [Decimal("80000"),Decimal("90000"),Decimal("100000"),Decimal("100000.01")]:
                left = sorted(e.clause_id for e in local.find_approval_path("采购", amount))
                right = sorted(e.clause_id for e in remote.find_approval_path("采购", amount))
                assert left == right, (as_of,amount,left,right)
                cases.append(dict(as_of=str(as_of),amount=str(amount),clause_ids=right))
        checks.append(dict(name="temporal_monetary_consistency",passed=True,cases=cases))
        checks.append(dict(name="source_location_from_db",passed=True,
            source=Neo4jReadOnlyGraph(driver,database).find_by_matter("采购")[0].source_uri))
        report=dict(backend="real-neo4j",checks=checks)
        (ROOT / "reports/graph-integrity.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        print("GRAPH_INTEGRITY_OK checks=4 temporal_amount_cases=16",after)
    finally:
        driver.close()


if __name__ == "__main__": main()
