"""Bounded, inspectable graph-tool plan. No arbitrary Cypher is accepted here."""
from typing import Literal
from pydantic import Field
from .contracts import Contract, AmountCondition


class QueryTask(Contract):
    matter: str
    operation: Literal['approval','materials','preconditions','risk','exception','overview']


class QueryPlan(Contract):
    tasks: list[QueryTask] = Field(default_factory=list,max_length=8)
    amount: AmountCondition | None = None
    decision: Literal['execute','clarify','no_answer'] = 'execute'
    clarification: str = ''
    expand_dependencies: bool = False
    provider: Literal['lexical','model'] = 'lexical'
    entity_resolution: dict = Field(default_factory=dict)


def plan_question(question,linker,semantic_resolution=None):
    candidates=linker.link(question,'BusinessMatter')
    matters=list(dict.fromkeys(c.value for c in candidates))
    # After a clarification, use the explicitly supplied matter as the answer,
    # not a conflicting generic mention in the original question.
    if '；用户补充：' in question:
        original=question.split('；用户补充：',1)[0]
        original_matters=list(dict.fromkeys(c.value for c in linker.link(original,'BusinessMatter')))
        supplement=question.rsplit('；用户补充：',1)[1]
        resolved=linker.link(supplement,'BusinessMatter')
        if len(original_matters)==1:
            matters=original_matters
        elif resolved:matters=list(dict.fromkeys(c.value for c in resolved))
    amount=linker.amount(question)
    if not matters and semantic_resolution:
        if semantic_resolution['decision']=='matched':matters=[semantic_resolution['matter']]
        elif semantic_resolution['decision'] in {'clarify','unavailable'}:
            names=[c['matter'] for c in semantic_resolution.get('candidates',[])]
            return QueryPlan(amount=amount,decision='clarify',entity_resolution=semantic_resolution,
                clarification='暂时无法唯一确定业务事项，请明确选择：'+('、'.join(names) if names else '采购、采购付款、合同签署、费用报销或供应商准入')+'。')
    if not matters:
        needs=any(w in question for w in ['谁','材料','凭证','哪个','这个业务','怎么办','前置条件'])
        return QueryPlan(amount=amount,decision='clarify' if needs else 'no_answer',entity_resolution=semantic_resolution or {},
                         clarification='请明确业务事项：采购、采购付款、合同签署、费用报销或供应商准入。')
    risk=any(w in question for w in ['风险','关联交易','关联关系'])
    exception=any(w in question for w in ['例外','简化','模板','核心条款','公共交通'])
    material=any(w in question for w in ['材料','资料','准备','缺少','凭证'])
    approval=any(w in question for w in ['谁','审批','审核','角色','顺序','负责人','签字'])
    prerequisite=any(w in question for w in ['前置','条件','能否','能不能','可以','没有','缺','能付款'])
    explicit_multiple=any(w in question for w in ['分别','同时','以及','和','、','及'])
    # Distinct named matters need a clarified choice unless the user asks to combine them.
    connected='采购付款' in matters and '合同签署' in matters
    if len(matters)>1 and not explicit_multiple and not connected:
        return QueryPlan(amount=amount,decision='clarify',clarification='您指的是'+ '、'.join(matters)+'中的哪一项？若都需要，请明确说分别查询。')
    tasks=[]
    for matter in matters:
        operations=[]
        if exception:operations.append('exception')
        if risk:operations.append('risk')
        if material:operations.append('materials')
        if approval:operations.append('approval')
        if (matter=='采购付款' and (prerequisite or not operations)):operations.append('preconditions')
        if not operations:operations.append('overview')
        tasks.extend(QueryTask(matter=matter,operation=op) for op in dict.fromkeys(operations))
    if len(tasks)>8:
        return QueryPlan(decision='clarify',clarification='本次问题涉及事项过多，请拆成不超过两类事项查询。')
    return QueryPlan(tasks=tasks,amount=amount,expand_dependencies=prerequisite and '采购付款' in matters,
                     entity_resolution=semantic_resolution or {})
