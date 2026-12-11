"""Business applicability is distinct from the authenticated access role."""
from .contracts import BusinessContext


def scope_decision(clause,context:BusinessContext):
    missing=[]
    for name,allowed in [('department',clause.applicable_departments),
                         ('business_role',clause.applicable_business_roles)]:
        value=getattr(context,name)
        if allowed and value is None:missing.append(name)
        elif allowed and value not in allowed:return 'not_applicable',[]
    return ('needs_context' if missing else 'applicable'),missing


def evaluate_exception(rule,context:BusinessContext):
    missing=[name for name in rule.all_of if name not in context.conditions]
    failed=[name for name in rule.all_of if context.conditions.get(name) is False]
    if failed:status='not_applicable'
    elif missing:status='needs_confirmation'
    elif rule.manual_confirmation:status='manual_confirmation'
    else:status='conditions_met'
    return {'rule_id':rule.id,'condition':rule.condition,'required_conditions':rule.all_of,
        'effect':rule.effect,'status':status,'missing_conditions':missing,
        'failed_conditions':failed,'undefined_fields':rule.undefined_fields,
        'retained_requirements':rule.retained_requirements,
        'basis':'user_declared_scenario_not_verified_business_completion'}
