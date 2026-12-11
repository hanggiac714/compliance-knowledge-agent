from compliance_agent.delivery_gate import evaluate
RULES=dict(quality_min=1,model_calls_max=3,total_tokens_max=10000,regression_ratio_max=1.25)
def row(**values):return dict(correct=True,model_calls=1,provider='model',reported_tokens=2,cost_amount='0.000006',currency='USD')|values

def test_quality_and_cost_failures_are_independent():
    baseline=evaluate([row()],RULES,require_priced=True)
    assert baseline['passed']
    assert 'quality_regression' in evaluate([row(correct=False)],RULES,baseline,require_priced=True)['reasons']
    increased=evaluate([row(reported_tokens=40,cost_amount='.00012')],RULES,baseline,require_priced=True)
    assert increased['quality']==1 and 'priced_cost_regression' in increased['reasons']

def test_lexical_and_missing_usage_cannot_satisfy_model_release():
    result=evaluate([row(model_calls=0,provider='lexical')],RULES)
    assert not result['passed'] and 'actual_model_required' in result['reasons']
    assert not evaluate([row(reported_tokens=None)],RULES)['passed']

def test_unknown_price_does_not_become_priced_pass():
    result=evaluate([row(cost_amount=None,currency=None)],RULES)
    assert result['passed'] and result['cost_gate']=='unknown_price_usage_budget_only' and result['cost_amount'] is None
    assert not evaluate([row(cost_amount=None)],RULES,require_priced=True)['passed']
