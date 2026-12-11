"""Inspectable passage baselines for architecture experiments, not a QA endpoint.

Callers must supply a role/date-visible catalogue. Scores are lexical character
bigrams, not neural embeddings. A passage hit never grants a business approval.
"""
from .applicability import scope_decision
from .entity_linker import EntityLinker


def rank_passages(question, clauses, limit=3):
    if not 1 <= limit <= 20:raise ValueError('retrieval_limit_out_of_range')
    def grams(text):return {text[i:i+2] for i in range(len(text)-1)}
    query=grams(question)
    scores=[(len(query & grams(clause.text))/max(1,len(query)),clause) for clause in clauses]
    scores.sort(key=lambda row:(-row[0],row[1].id))
    return [dict(clause_id=c.id,text=c.text,source_id=c.source_id,version_id=c.version_id,score=score)
            for score,c in scores[:limit] if score>0]


def conditioned_passages(question,clauses,context,limit=3):
    """Text recall plus explicit applicability gates and visible dependencies.

    It returns candidates and missing context; it does not generate an answer.
    Metadata is the reviewed structured catalogue, not inferred by this function.
    """
    catalogue={c.id:c for c in clauses};amount=EntityLinker.amount(question)
    eligible=[];missing=set()
    for clause in clauses:
        status,required=scope_decision(clause,context)
        if status=='not_applicable':continue
        if required:
            missing.update(required)
            continue
        if amount and clause.amount_condition and not clause.amount_condition.overlaps(amount):continue
        eligible.append(clause)
    ranked=rank_passages(question,eligible,limit)
    ids={item['clause_id'] for item in ranked}
    related=[]
    eligible_ids={c.id for c in eligible}
    for item in ranked:
        for target in catalogue[item['clause_id']].dependencies:
            if target in eligible_ids and target not in ids:
                ids.add(target);clause=catalogue[target]
                related.append(dict(clause_id=target,text=clause.text,source_id=clause.source_id,version_id=clause.version_id))
    return dict(passages=ranked,dependencies=related,missing_context=sorted(missing),
                scope='candidate_retrieval_only_not_a_business_decision')
