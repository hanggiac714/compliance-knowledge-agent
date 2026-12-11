from __future__ import annotations
from datetime import date
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceDocument(Contract):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    uri: str = Field(min_length=1)
    page: int | None = Field(default=None, ge=1)
    section: str | None = None
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    synthetic: bool = True
    original_uri: str | None = None
    original_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    source_format: str | None = None
    normalization_uri: str | None = None
    normalization_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class SourceLocation(Contract):
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    page: int | None = Field(default=None, ge=1)
    paragraph: int | None = Field(default=None, ge=1)
    table: int | None = Field(default=None, ge=1)
    row: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def ordered(self):
        if self.line_end < self.line_start:
            raise ValueError("source line range reversed")
        return self


class PolicyVersion(Contract):
    id: str = Field(min_length=1)
    policy_id: str = Field(min_length=1)
    effective_from: date
    effective_until: date | None = None  # exclusive
    status: Literal["active", "superseded", "draft"]

    @model_validator(mode="after")
    def interval(self):
        if self.effective_until and self.effective_until <= self.effective_from:
            raise ValueError("effective_until must follow effective_from")
        return self


class AmountCondition(Contract):
    operator: Literal["gt", "gte", "lt", "lte", "eq"]
    value: Decimal = Field(ge=0, allow_inf_nan=False)
    currency: Literal["CNY"] = "CNY"

    def matches(self, amount: Decimal | float | int) -> bool:
        amount = Decimal(str(amount))
        return {"gt": amount > self.value, "gte": amount >= self.value,
                "lt": amount < self.value, "lte": amount <= self.value,
                "eq": amount == self.value}[self.operator]

    def overlaps(self, other: "AmountCondition") -> bool:
        def bounds(condition):
            value, op = condition.value, condition.operator
            if op == "eq":
                return value, True, value, True
            if op in {"gt", "gte"}:
                return value, op == "gte", Decimal("Infinity"), False
            return Decimal(0), True, value, op == "lte"
        a, ai, b, bi = bounds(self)
        c, ci, d, di = bounds(other)
        lower, upper = max(a, c), min(b, d)
        if lower < upper:
            return True
        return lower == upper and (ai if lower == a else True) and (ci if lower == c else True) and (bi if upper == b else True) and (di if upper == d else True)


class ApprovalStep(Contract):
    order: int = Field(ge=1)
    role: str = Field(min_length=1)


class BusinessContext(Contract):
    """User-declared business scenario; never grants document access."""
    department: str | None = Field(default=None,min_length=1,max_length=100)
    business_role: str | None = Field(default=None,min_length=1,max_length=100)
    conditions: dict[str,StrictBool] = Field(default_factory=dict,max_length=20)

    @model_validator(mode='after')
    def bounded_condition_names(self):
        if any(not key.strip() or len(key)>100 for key in self.conditions):
            raise ValueError('invalid_business_condition_name')
        return self


class ExceptionRule(Contract):
    id: str = Field(min_length=1)
    condition: str = Field(min_length=1)
    all_of: list[str] = Field(min_length=1,max_length=10)
    effect: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    manual_confirmation: bool = False
    undefined_fields: list[str] = Field(default_factory=list)
    retained_requirements: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def grounded_rule(self):
        if len(self.all_of)!=len(set(self.all_of)) or any(not x.strip() for x in self.all_of):
            raise ValueError('exception_conditions_must_be_distinct_nonempty')
        if any(value not in self.quote for value in [self.condition,self.effect,*self.all_of,*self.undefined_fields]):
            raise ValueError('exception_fields_must_be_literal_in_quote')
        if self.undefined_fields and not self.manual_confirmation:
            raise ValueError('undefined_conditions_require_manual_confirmation')
        return self


class Clause(Contract):
    id: str = Field(min_length=1)
    version_id: str = Field(min_length=1)
    title: str
    text: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    location: SourceLocation | None = None
    applies_to: list[str] = Field(default_factory=list)
    approval_roles: list[str] = Field(default_factory=list)
    approval_steps: list[ApprovalStep] = Field(default_factory=list)
    amount_condition: AmountCondition | None = None
    required_materials: list[str] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)
    allowed_roles: list[Literal['employee','compliance','admin']] = Field(default_factory=lambda: ["employee", "compliance"])
    applicable_departments: list[str] = Field(default_factory=list)
    applicable_business_roles: list[str] = Field(default_factory=list)
    exception_rules: list[ExceptionRule] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def ordered_steps(self):
        orders = [step.order for step in self.approval_steps]
        if orders and orders != list(range(1, len(orders) + 1)):
            raise ValueError("approval steps must have contiguous order starting at 1")
        if self.approval_steps and [step.role for step in self.approval_steps] != self.approval_roles:
            raise ValueError("approval roles must match ordered steps")
        if self.approval_roles and not self.approval_steps:
            raise ValueError('approval_roles_require_ordered_steps')
        if len({rule.id for rule in self.exception_rules})!=len(self.exception_rules):
            raise ValueError('duplicate_exception_rule_ids')
        for rule in self.exception_rules:
            if not rule.id.startswith(self.id+'#') or rule.condition not in self.exceptions or rule.quote not in self.text:
                raise ValueError('exception_rule_must_belong_to_clause_and_original_text')
            if any(value not in self.text for value in rule.retained_requirements):
                raise ValueError('retained_requirements_must_be_in_clause')
        return self


class PolicyDataset(Contract):
    documents: list[SourceDocument]
    versions: list[PolicyVersion]
    clauses: list[Clause]

    @model_validator(mode="after")
    def references(self):
        for kind, rows in [("documents", self.documents), ("versions", self.versions), ("clauses", self.clauses)]:
            ids = [row.id for row in rows]
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate ids in {kind}")
        docs = {d.id for d in self.documents}
        versions = {v.id: v for v in self.versions}
        for clause in self.clauses:
            if clause.source_id not in docs or clause.version_id not in versions:
                raise ValueError(f"unknown source/version for {clause.id}")
        published = [v for v in self.versions if v.status != "draft"]
        for i, a in enumerate(published):
            for b in published[i + 1:]:
                if a.policy_id == b.policy_id and a.effective_from < (b.effective_until or date.max) and b.effective_from < (a.effective_until or date.max):
                    raise ValueError(f"overlapping published versions {a.id}/{b.id}")
        return self
