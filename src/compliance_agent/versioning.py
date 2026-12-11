from __future__ import annotations

from datetime import date
from .contracts import PolicyDataset, Clause


def active_version_ids(dataset: PolicyDataset, as_of: date | None = None) -> set[str]:
    as_of = as_of or date.today()
    return {v.id for v in dataset.versions if v.status != "draft" and v.effective_from <= as_of
            and (v.effective_until is None or as_of < v.effective_until)}


def current_clauses(dataset: PolicyDataset, as_of: date | None = None) -> list[Clause]:
    ids = active_version_ids(dataset, as_of)
    return [clause for clause in dataset.clauses if clause.version_id in ids]
