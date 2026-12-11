"""Explicit scenario and extraction metrics; failures remain in the denominator."""
from datetime import date
from .governance import ImpactRequest, ConflictScanRequest, impact_analysis, conflict_candidates


def evaluate_scenario(graph, case):
    kind = case['kind']
    expected = set(case.get('expected', []))
    if kind == 'hidden':
        try:
            impact_analysis(graph, ImpactRequest(clause_id=case['seed'], as_of=graph.as_of))
        except KeyError:
            return dict(passed=True, category=kind)
        return dict(passed=False, category=kind, root_cause='hidden_seed_visible')
    if kind == 'impact':
        actual = impact_analysis(graph, ImpactRequest(clause_id=case['seed'], as_of=graph.as_of,
                                 max_depth=case['max_depth'], max_results=case.get('max_results',50)))
        found = {x['clause_id'] for x in actual['impacts']}
        passed = expected == found and actual['complete'] == case['complete']
        return dict(passed=passed, category=kind, expected=sorted(expected), found=sorted(found),
                    recall=len(expected & found)/len(expected) if expected else None,
                    complete=actual['complete'], root_cause=None if passed else 'impact_or_completeness_mismatch')
    if kind in {'conflict','conflict_limited'}:
        actual = conflict_candidates(graph, ConflictScanRequest(as_of=graph.as_of,max_pairs=case.get('max_pairs',5000)))
        if kind == 'conflict_limited':
            passed=not actual['complete'] and 'max_pairs' in actual['limits_reached']
            return dict(passed=passed,category=kind,root_cause=None if passed else 'scan_budget_not_explicit')
        found={tuple(sorted(x['clause_fingerprints'])) for x in actual['candidates']
               if all(identity.startswith('ADV-') for identity in x['clause_fingerprints'])}
        expected={tuple(sorted(pair)) for pair in case['expected_pairs']}
        return dict(passed=found==expected, category=kind, found=sorted(found), expected=sorted(expected),
                    precision=len(found & expected)/len(found) if found else None,
                    recall=len(found & expected)/len(expected) if expected else None,
                    root_cause=None if found==expected else 'structural_candidate_mismatch')
    if kind == 'visible':
        identities={c.id for c in graph.active_clauses()}
        passed=set(case['present']) <= identities and not set(case['absent']) & identities
        return dict(passed=passed,category=kind,root_cause=None if passed else 'version_filter_mismatch')
    raise ValueError('unknown_scenario_kind')


def extraction_quality(text, expected, reviewed):
    """Quote validity and field exact match are independent of human approval."""
    facts=reviewed.get('payload',{}).get('facts',[])
    fields={kind:dict(expected=set(),found=set()) for kind in ['role','material']}
    for fact in expected:
        fields[fact['kind']]['expected'].add(fact['value'])
    grounded=0
    for fact in facts:
        grounded += bool(fact.get('quote') and fact['quote'] in text and fact.get('value') and fact['value'] in fact['quote'])
        if fact.get('kind') in fields:
            fields[fact['kind']]['found'].add(fact.get('value'))
    results={}
    for kind, values in fields.items():
        wanted,found=values['expected'], values['found']
        results[kind]=dict(expected=sorted(wanted),found=sorted(found),true_positive=len(wanted & found),
                           false_positive=len(found-wanted),false_negative=len(wanted-found))
    return dict(quote_valid=grounded,total_facts=len(facts),fields=results,
                source_check_status=reviewed['status'],human_approval='not_performed',
                scope='exact role/material labels; no legal-semantic or approval-order correctness claim')
