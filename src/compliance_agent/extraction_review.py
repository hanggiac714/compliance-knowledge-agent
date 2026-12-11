"""验证外部抽取结果并保存可回放记录；不把模型输出直接写入图谱。"""
import hashlib
import json
from pathlib import Path
from datetime import date
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from .contracts import Contract, AmountCondition, ExceptionRule


class QuotedValue(Contract):
    value: str = Field(min_length=1, max_length=1000)
    quote: str = Field(min_length=1, max_length=10000)


class QuotedStep(Contract):
    order: int = Field(ge=1)
    role: str = Field(min_length=1, max_length=100)
    quote: str = Field(min_length=1, max_length=10000)


class QuotedAmount(AmountCondition):
    quote: str = Field(min_length=1, max_length=10000)


class StructuredFields(Contract):
    approval_steps: list[QuotedStep] = Field(default_factory=list,max_length=20)
    amount_condition: QuotedAmount | None = None
    applicable_departments: list[QuotedValue] = Field(default_factory=list,max_length=20)
    applicable_business_roles: list[QuotedValue] = Field(default_factory=list,max_length=20)
    effective_from: QuotedValue | None = None
    exceptions: list[QuotedValue] = Field(default_factory=list,max_length=20)
    dependencies: list[QuotedValue] = Field(default_factory=list,max_length=20)


class ExtractedFact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(pattern="^(role|material|risk|exception|threshold|precondition)$")
    value: str = Field(min_length=1)
    quote: str = Field(min_length=1)


class ExtractionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    facts: list[ExtractedFact]
    fields: StructuredFields | None = None


def review_extraction(source_text: str, payload: dict) -> dict:
    errors = []
    try:
        parsed = ExtractionPayload.model_validate(payload)
        for index, fact in enumerate(parsed.facts):
            if fact.quote not in source_text:
                errors.append(f"facts[{index}]: quote_not_in_source")
            if fact.value not in fact.quote:
                errors.append(f"facts[{index}]: value_not_in_quote")
        fields=parsed.fields
        if fields:
            quoted=[*fields.applicable_departments,*fields.applicable_business_roles,*fields.exceptions,*fields.dependencies]
            if fields.effective_from:quoted.append(fields.effective_from)
            for index,item in enumerate(quoted):
                if item.quote not in source_text or item.value not in item.quote:
                    errors.append(f'fields[{index}]: value_or_quote_not_grounded')
            for index,step in enumerate(fields.approval_steps):
                if step.quote not in source_text or step.role not in step.quote:
                    errors.append(f'approval_steps[{index}]: value_or_quote_not_grounded')
            if [s.order for s in fields.approval_steps]!=list(range(1,len(fields.approval_steps)+1)):
                errors.append('approval_steps: invalid_order')
            # Literal occurrence and order only. Human review must still decide
            # whether these are approval roles rather than applicants/readers.
            cursor=-1
            for step in fields.approval_steps:
                quote_position=source_text.find(step.quote)
                role_position=step.quote.find(step.role)
                position=quote_position+role_position
                if quote_position<0 or role_position<0 or position<=cursor:
                    errors.append('approval_steps: source_order_mismatch')
                else:cursor=position
            if fields.amount_condition:
                from .entity_linker import EntityLinker
                value=fields.amount_condition
                if value.quote not in source_text or EntityLinker.amount(value.quote)!=AmountCondition.model_validate(value.model_dump(exclude={'quote'})):
                    errors.append('amount_condition: operator_or_value_not_grounded')
            if fields.effective_from:
                try:date.fromisoformat(fields.effective_from.value)
                except ValueError:errors.append('effective_from: iso_date_required')
            roles=list(dict.fromkeys(fact.value for fact in parsed.facts if fact.kind=='role'))
            if fields.approval_steps and roles and roles!=[step.role for step in fields.approval_steps]:
                errors.append('approval_steps: inconsistent_legacy_roles')
            for fact in parsed.facts:
                if fact.kind=='threshold' and fields.amount_condition:
                    from .entity_linker import EntityLinker
                    if EntityLinker.amount(fact.quote)!=AmountCondition.model_validate(fields.amount_condition.model_dump(exclude={'quote'})):
                        errors.append('amount_condition: inconsistent_legacy_threshold')
    except ValidationError as exc:
        errors.append(str(exc))
    return {"status": "rejected" if errors else "pending_review", "errors": errors,
            "source_sha256": hashlib.sha256(source_text.encode()).hexdigest(),
            "source_text": source_text, "payload": payload}


def save_review(directory: Path, record: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(json.dumps(record, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    path = directory / f"{digest}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def replay_review(path: Path) -> dict:
    record = json.loads(path.read_text(encoding="utf-8"))
    return review_extraction(record["source_text"], record["payload"])
