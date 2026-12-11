import copy
from datetime import date
from decimal import Decimal
from pathlib import Path
import pytest
from pydantic import ValidationError
from compliance_agent.contracts import PolicyDataset
from compliance_agent.entity_linker import EntityLinker
from compliance_agent.graph_store import ComplianceGraph, load_default_graph
from compliance_agent.provenance import validate_provenance


def test_all_sample_facts_match_real_source_ranges():
    graph = load_default_graph()
    assert validate_provenance(graph.dataset, Path(__file__).parents[1]) == []
    assert all(d.page is None for d in graph.dataset.documents)


def test_duplicate_ids_and_overlap_cannot_enter_graph():
    raw = load_default_graph().dataset.model_dump(mode="json")
    duplicate = copy.deepcopy(raw)
    duplicate["clauses"].append(duplicate["clauses"][0])
    with pytest.raises(ValidationError, match="duplicate ids"):
        PolicyDataset.model_validate(duplicate)
    raw["versions"][1]["effective_until"] = "2026-02-01"
    with pytest.raises(ValidationError, match="overlapping"):
        PolicyDataset.model_validate(raw)


@pytest.mark.parametrize("text,expected", [
    ("采购100000元", ["CLAUSE-PROC-003"]),
    ("采购100000.01元", ["CLAUSE-PROC-001"]),
    ("采购不超过10万元", ["CLAUSE-PROC-003"]),
    ("采购超过10万元", ["CLAUSE-PROC-001"]),
    ("采购低于12万元", ["CLAUSE-PROC-001", "CLAUSE-PROC-003"]),
])
def test_query_ranges_preserve_exact_monetary_boundaries(text, expected):
    graph = load_default_graph()
    amount = EntityLinker.amount(text)
    assert sorted(e.clause_id for e in graph.find_approval_path("采购", amount)) == expected


def test_old_date_does_not_use_new_version_and_new_date_does_not_use_old():
    dataset = load_default_graph().dataset
    old = ComplianceGraph(dataset, date(2025,12,31))
    new = ComplianceGraph(dataset, date(2026,1,1))
    assert [e.clause_id for e in old.find_approval_path("采购", Decimal(90000))] == ["CLAUSE-PROC-2025-001"]
    assert [e.clause_id for e in new.find_approval_path("采购", Decimal(90000))] == ["CLAUSE-PROC-003"]


def test_unsupported_extracted_material_is_rejected():
    dataset = load_default_graph().dataset.model_copy(deep=True)
    dataset.clauses[0].required_materials.append("虚构材料")
    errors = validate_provenance(dataset, Path(__file__).parents[1])
    assert "CLAUSE-PROC-001: unsupported_required_materials" in errors
