from __future__ import annotations
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from compliance_agent.contracts import PolicyDataset
from compliance_agent.provenance import validate_provenance

def main() -> int:
    dataset = PolicyDataset.model_validate_json((ROOT / "data/policies/sample_policies.json").read_text(encoding="utf-8"))
    document_ids = {x.id for x in dataset.documents}
    version_ids = {x.id for x in dataset.versions}
    clause_ids = {x.id for x in dataset.clauses}
    errors = validate_provenance(dataset, ROOT)
    for clause in dataset.clauses:
        if clause.version_id not in version_ids: errors.append(f"{clause.id}: unknown version")
        if clause.source_id not in document_ids: errors.append(f"{clause.id}: unknown source")
    count = 0
    for line_no, line in enumerate((ROOT / "data/eval/questions.jsonl").read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip(): continue
        count += 1
        unknown = set(json.loads(line).get("expected_clause_ids", [])) - clause_ids
        if unknown: errors.append(f"eval line {line_no}: unknown clauses {sorted(unknown)}")
    if errors:
        print("DATASET_INVALID\n" + "\n".join(errors)); return 1
    print(f"DATASET_VALID documents={len(document_ids)} versions={len(version_ids)} clauses={len(clause_ids)} eval_questions={count}")
    return 0

if __name__ == "__main__": raise SystemExit(main())
