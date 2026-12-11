from __future__ import annotations
from dataclasses import dataclass,field
from .entity_linker import EntityLinker,EntityCandidate
from .graph_store import ComplianceGraph,Evidence
from .query_plan import QueryPlan,plan_question
from .contracts import BusinessContext
from .applicability import scope_decision,evaluate_exception


@dataclass
class QAResult:
    status: str
    intent: str
    answer: str
    evidence: list[Evidence]=field(default_factory=list)
    entities: list[EntityCandidate]=field(default_factory=list)
    needs_clarification: bool=False
    plan: dict=field(default_factory=dict)
    facts: list[dict]=field(default_factory=list)
    rule_judgments: list[str]=field(default_factory=list)
    limitations: list[str]=field(default_factory=list)
    exception_evaluations: list[dict]=field(default_factory=list)


class ComplianceQA:
    def __init__(self,graph:ComplianceGraph,linker:EntityLinker|None=None):
        self.graph=graph
        self.linker=linker

    def answer(self,question:str,context:BusinessContext|None=None)->QAResult:
        context=context or BusinessContext()
        clauses=self.graph.active_clauses()
        linker=self.linker or EntityLinker(clauses=clauses)
        entities=linker.link(question)
        from .model_planner import planning_mode,plan_with_model
        if planning_mode()=='model':
            plan=plan_with_model(question,clauses)
        else:
            semantic_resolution=None
            if not linker.link(question,'BusinessMatter'):
                from .semantic import semantic_enabled,resolve_semantically
                if semantic_enabled():
                    try:semantic_resolution=resolve_semantically(question,clauses)
                    except Exception:semantic_resolution={'method':'bge_onnx_cpu','decision':'unavailable','candidates':[]}
            plan=plan_question(question,linker,semantic_resolution)
        if plan.decision=='clarify':
            return QAResult('clarification','clarification',plan.clarification,entities=entities,
                            needs_clarification=True,plan=plan.model_dump(mode='json'))
        if plan.decision=='no_answer':
            return QAResult('no_answer','unknown','当前可见制度中未找到该业务的依据。',entities=entities,plan=plan.model_dump(mode='json'))
        selected={}
        missing=[]
        context_missing=set()
        fields={'approval':'approval_roles','materials':'required_materials','risk':'risks',
                'exception':'exceptions','preconditions':'preconditions'}
        for task in plan.tasks:
            from .execution import consume
            consume('tool_calls')
            matches=[]
            for clause in self.graph.clauses_for_matter(task.matter):
                if task.matter not in clause.applies_to:continue
                if task.operation!='overview' and not getattr(clause,fields[task.operation]):continue
                if plan.amount and clause.amount_condition and not clause.amount_condition.overlaps(plan.amount):continue
                applicability,required=scope_decision(clause,context)
                if applicability=='not_applicable':continue
                if required:
                    context_missing.update(required)
                    continue
                matches.append(clause)
            if not matches:missing.append(task.matter+':'+task.operation)
            selected.update({c.id:c for c in matches})
        if context_missing:
            labels={'department':'所属部门','business_role':'业务岗位'}
            return QAResult('clarification','applicability','请在业务条件中补充'+ '、'.join(labels[k] for k in sorted(context_missing))+'，以判断制度适用范围。',
                entities=entities,needs_clarification=True,plan=plan.model_dump(mode='json'))
        if missing:
            return QAResult('no_answer','unknown','当前可见制度不足以完整回答这些查询，请联系制度负责人确认。',
                            entities=entities,plan=plan.model_dump(mode='json'),limitations=['未满足的查询：'+ '、'.join(missing)])
        if plan.expand_dependencies:
            dependencies=self.graph.dependency_clauses(list(selected))
            dependency_scopes=[scope_decision(c,context)[0] for c in dependencies]
            if 'not_applicable' in dependency_scopes:
                return QAResult('no_answer','applicability','关联制度不适用于当前业务部门或岗位，不能据此拼接完整结论。',
                    entities=entities,plan=plan.model_dump(mode='json'))
            if 'needs_context' in dependency_scopes:
                return QAResult('clarification','applicability','关联制度也有适用范围限制，请补充或核对业务部门与岗位后查询。',
                    entities=entities,needs_clarification=True,plan=plan.model_dump(mode='json'))
            selected.update({c.id:c for c in dependencies})
        if not selected:
            return QAResult('no_answer','unknown','当前可见制度中没有足够依据。',entities=entities,plan=plan.model_dump(mode='json'))
        evidence=[self.graph.evidence_for_clause(c) for c in selected.values()]
        from .execution import evidence_budget
        evidence_budget(evidence)
        facts=[]
        limitations=[]
        exception_evaluations=[]
        for clause in selected.values():
            facts.append({'clause_id':clause.id,'matters':clause.applies_to,
                'approval_steps':[s.model_dump() for s in clause.approval_steps],
                'amount_condition':clause.amount_condition.model_dump(mode='json') if clause.amount_condition else None,
                'materials':clause.required_materials,'preconditions':clause.preconditions,
                'exceptions':clause.exceptions,'risks':clause.risks,
                'applicable_departments':clause.applicable_departments,
                'applicable_business_roles':clause.applicable_business_roles,
                'exception_rules':[r.model_dump() for r in clause.exception_rules]})
            exception_evaluations.extend(evaluate_exception(rule,context)|{'clause_id':clause.id} for rule in clause.exception_rules)
            if clause.exceptions:limitations.append('例外条件需要逐项核对，不能把简化审核解释为免审。')
            if '未规定' in clause.text:limitations.append('原文未规定的条件需人工确认，系统不补造阈值。')
        operations={task.operation for task in plan.tasks}
        matters={task.matter for task in plan.tasks}
        intent=('multi_hop' if len(matters)>1 else {'approval':'approval_path','materials':'required_material','preconditions':'precondition','risk':'risk','exception':'exception','overview':'overview'}.get(plan.tasks[0].operation,'overview'))
        judgments=[]
        for evaluation in exception_evaluations:
            if evaluation['status']=='conditions_met':
                judgments.append('按用户声明的业务条件，满足例外“'+evaluation['condition']+'”的已知条件，可适用“'+evaluation['effect']+'”；仍保留原文审核要求，未执行业务审批。')
            elif evaluation['status']=='not_applicable':
                judgments.append('用户声明的业务条件不满足例外“'+evaluation['condition']+'”，不能据此采用“'+evaluation['effect']+'”。')
            elif evaluation['status']=='manual_confirmation':
                limitations.append('例外仍需人工确认：'+ '、'.join(evaluation['undefined_fields'])+'；不自动认定例外适用。')
            else:
                limitations.append('尚未确认例外条件：'+'、'.join(evaluation['missing_conditions'])+'；只解释规则，不认定例外已适用。')
        if any(word in question for word in ['是否适用','能否简化','可以简化','能不能简化']):
            unknown=[name for e in exception_evaluations if e['status']=='needs_confirmation' for name in e['missing_conditions']]
            if unknown:
                return QAResult('clarification','exception','请在业务条件中明确：'+'、'.join(dict.fromkeys(unknown))+'。条件不完整时不能认定例外适用。',
                    entities=entities,needs_clarification=True,plan=plan.model_dump(mode='json'))
        if plan.amount:
            judgments.append('金额条件与各条款适用范围进行区间求交；边界条件保留原运算符。')
        if plan.expand_dependencies:judgments.append('沿条款显式依赖关系查询关联审核要求；不代表流程已完成。')
        if any(c.preconditions for c in selected.values()):
            judgments.append('满足全部前置条件后才可继续提交；系统只解释要求，不执行或批准付款。')
        answer='制度依据：\n'+'\n'.join(e.text for e in evidence)
        if judgments:answer+='\n规则解释：'+'；'.join(judgments)
        return QAResult('answered',intent,answer,evidence,entities,plan=plan.model_dump(mode='json'),
                        facts=facts,rule_judgments=judgments,limitations=list(dict.fromkeys(limitations)),exception_evaluations=exception_evaluations)
