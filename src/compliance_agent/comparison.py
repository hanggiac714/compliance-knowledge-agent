"""Compare visible facts at two effective dates; never infer repeal from missing data."""
from .contracts import Contract
from pydantic import model_validator, Field
from datetime import date
from .backend import build_graph


class CompareRequest(Contract):
    matter: str = Field(min_length=1,max_length=100)
    before: date
    after: date

    @model_validator(mode='after')
    def chronological(self):
        if self.before >= self.after:
            raise ValueError('before_must_precede_after')
        return self


def facts_at(matter,as_of,role):
    graph=build_graph(as_of,role)
    try:
        clauses=[c for c in graph.active_clauses() if matter in c.applies_to]
        return [{'clause_id':c.id,'version_id':c.version_id,'text':c.text,
                 'amount_condition':c.amount_condition.model_dump(mode='json') if c.amount_condition else None,
                 'approval_steps':[s.model_dump() for s in c.approval_steps],
                 'materials':c.required_materials,'exceptions':c.exceptions,
                 'applicable_departments':c.applicable_departments,
                 'applicable_business_roles':c.applicable_business_roles,
                 'exception_rules':[rule.model_dump() for rule in c.exception_rules],
                 'evidence':graph.evidence_for_clause(c).__dict__} for c in clauses]
    finally:
        if hasattr(graph,'close'):graph.close()


def compare_versions(request,role):
    before=facts_at(request.matter,request.before,role)
    after=facts_at(request.matter,request.after,role)
    # Values are facts from visible clauses, not an LLM's interpretation of legal change.
    return {'matter':request.matter,'before':str(request.before),'after':str(request.after),
            'before_facts':before,'after_facts':after,
            'status':'compared' if before and after else 'insufficient_evidence',
            'limitations':['未查到条款不等于原制度没有要求；只比较当前身份可见且已入库的事实。'],
            'explanation_type':'structured_policy_facts'}
