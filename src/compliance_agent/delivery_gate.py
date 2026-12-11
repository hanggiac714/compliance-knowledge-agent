"""Executable quality/usage/priced-cost gate, separate from historical holdout."""
from decimal import Decimal


def evaluate(rows,rules,baseline=None,*,require_priced=False):
    reasons=[]
    quality=sum(bool(row['correct']) for row in rows)/len(rows) if rows else 0
    if quality<rules['quality_min']:reasons.append('quality_regression')
    if not rows or any(row['model_calls']<1 for row in rows):reasons.append('actual_model_required')
    if any(row.get('provider')!='model' for row in rows):reasons.append('validated_model_plan_required')
    if any(row['model_calls']>rules['model_calls_max'] for row in rows):reasons.append('model_call_budget')
    if any(row.get('reported_tokens') is None for row in rows):reasons.append('reported_usage_required')
    tokens=sum(row.get('reported_tokens') or 0 for row in rows)
    if tokens>rules['total_tokens_max']:reasons.append('token_budget')
    priced=bool(rows) and all(row.get('cost_amount') is not None for row in rows)
    if require_priced and not priced:reasons.append('priced_cost_required')
    currencies={row.get('currency') for row in rows if row.get('cost_amount') is not None}
    if len(currencies)>1:reasons.append('mixed_currency')
    amount=sum((Decimal(str(row['cost_amount'])) for row in rows),Decimal(0)) if priced else None
    if baseline:
        if tokens>baseline['reported_tokens']*rules['regression_ratio_max']:reasons.append('token_cost_regression')
        if priced and baseline.get('cost_amount') is not None:
            if currencies!={baseline['currency']} or amount>Decimal(str(baseline['cost_amount']))*Decimal(str(rules['regression_ratio_max'])):
                reasons.append('priced_cost_regression')
    return dict(passed=not reasons,reasons=reasons,quality=quality,cases=len(rows),reported_tokens=tokens,
        cost_amount=str(amount) if amount is not None else None,currency=next(iter(currencies)) if len(currencies)==1 else None,
        cost_gate='priced' if priced else 'unknown_price_usage_budget_only')
