"""Fail closed before importing sources whose text or structured facts drifted."""
import hashlib
import json
from pathlib import Path
from .contracts import PolicyDataset


def validate_provenance(dataset: PolicyDataset, root: Path) -> list[str]:
    root = root.resolve()
    errors = []
    documents = {d.id: d for d in dataset.documents}
    contents = {}
    normalizations = {}
    for document in dataset.documents:
        path = (root / document.uri).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            errors.append(f"{document.id}: missing_or_external_source")
            continue
        raw = path.read_bytes()
        if not document.sha256 or hashlib.sha256(raw).hexdigest() != document.sha256:
            errors.append(f"{document.id}: source_hash_mismatch")
        contents[document.id] = raw.decode("utf-8").splitlines()
        if document.original_uri or document.normalization_uri:
            try:
                for uri, expected in [(document.original_uri, document.original_sha256),
                                      (document.normalization_uri, document.normalization_sha256)]:
                    artifact = (root / (uri or '')).resolve()
                    if not uri or not artifact.is_relative_to(root) or not artifact.is_file() or hashlib.sha256(artifact.read_bytes()).hexdigest()!=expected:
                        raise ValueError('original_artifact_changed')
                metadata = json.loads((root/document.normalization_uri).read_text(encoding='utf-8'))
                if metadata['original_sha256']!=document.original_sha256 or metadata['normalized_sha256']!=document.sha256:
                    raise ValueError('normalization_hash_mismatch')
                normalizations[document.id] = metadata
            except (ValueError, KeyError, OSError, TypeError):
                errors.append(f'{document.id}: original_or_normalization_invalid')
    for clause in dataset.clauses:
        lines = contents.get(clause.source_id)
        if not lines or not clause.location:
            errors.append(f"{clause.id}: missing_location")
            continue
        loc = clause.location
        quote = "\n".join(lines[loc.line_start - 1:loc.line_end])
        if loc.line_end > len(lines) or quote != clause.text:
            errors.append(f"{clause.id}: clause_text_mismatch")
        metadata = normalizations.get(clause.source_id)
        if metadata:
            matching = [block for block in metadata['blocks'] if block['normalized_text']==clause.text
                        and all(block.get(key)==getattr(loc,key) for key in ['page','paragraph','table','row'])]
            if not matching:
                errors.append(f'{clause.id}: original_location_not_in_manifest')
        for field in ("approval_roles", "required_materials", "preconditions", "risks", "exceptions", "applicable_departments", "applicable_business_roles"):
            if any(value not in clause.text for value in getattr(clause, field)):
                errors.append(f"{clause.id}: unsupported_{field}")
        for rule in clause.exception_rules:
            if rule.quote not in clause.text:
                errors.append(f'{clause.id}: unsupported_exception_rule')
        if clause.amount_condition:
            value = str(clause.amount_condition.value)
            if value not in clause.text:
                errors.append(f"{clause.id}: unsupported_amount")
            from .entity_linker import EntityLinker
            parsed=EntityLinker.amount(clause.text)
            if parsed is None or parsed!=clause.amount_condition:
                errors.append(f'{clause.id}: amount_operator_or_value_not_grounded')
        cursor=0
        for step in clause.approval_steps:
            position=clause.text.find(step.role,cursor)
            if position<0:
                errors.append(f'{clause.id}: approval_order_not_grounded')
                break
            cursor=position+len(step.role)
    return errors
