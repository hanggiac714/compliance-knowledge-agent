from __future__ import annotations
import sys
import uuid
from datetime import date
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/'src'))
import streamlit as st
from compliance_agent.api import AskRequest,ask,session_store
from compliance_agent.access import principal_from_token
from compliance_agent.comparison import CompareRequest,compare_versions
from compliance_agent.admin_ui import render_admin
from compliance_agent.contracts import BusinessContext
from compliance_agent.backend import build_graph
from compliance_agent.governance_ui import render_governance

st.set_page_config(page_title="规知图谱制度问答",page_icon="📘")
st.title("规知图谱｜企业合规知识图谱与制度问答 Agent")
st.caption("合成演示制度；结论附原文、版本与关系依据。")
token=st.text_input("访问凭证（留空仅查看普通员工制度；会话需登录）",type='password')
principal=principal_from_token(token) if token else None
if token and principal is None:
    st.error('访问凭证无效')
    st.stop()
as_of=st.date_input('制度适用日期',value=date.today())
identity_key=(principal.subject if principal else None,str(as_of))
if st.session_state.get('identity_key')!=identity_key:
    st.session_state.identity_key=identity_key
    st.session_state.conversation=uuid.uuid4().hex
if st.button('新建会话'):
    st.session_state.conversation=uuid.uuid4().hex
question=st.text_area('请输入制度问题','采购金额超过10万元需要哪些审批？')
with st.expander('补充业务条件（用于判断适用范围与例外）'):
    st.caption('填写当前业务的实际情况；这些信息不会改变您的制度查看权限。未确认的条件请保留“不确定”。')
    department=st.text_input('所属部门（制度有部门限制时填写）',key='business-department')
    business_role=st.text_input('业务岗位（制度有岗位限制时填写）',key='business-role')
    scenario_conditions={}
    conditions=[]
    condition_graph=None
    try:
        condition_graph=build_graph(as_of,principal.role if principal else 'employee')
        conditions=sorted({name for clause in condition_graph.active_clauses()
            for rule in clause.exception_rules for name in rule.all_of})
    except Exception:
        st.info('暂时无法读取可见制度的例外条件，请稍后重试。')
    finally:
        if condition_graph is not None and hasattr(condition_graph,'close'):condition_graph.close()
    for condition in conditions:
        selection=st.selectbox(condition,['不确定','是','否'],key='condition-'+condition)
        if selection!='不确定':scenario_conditions[condition]=selection=='是'
if st.button('查询',type='primary'):
    request=AskRequest(question=question,as_of=as_of,
                       session_id=st.session_state.conversation if principal else None,
                       context=BusinessContext(department=department.strip() or None,business_role=business_role.strip() or None,conditions=scenario_conditions))
    try:
        result=ask(request,token if token else None)
        st.subheader(result.answer)
        st.write({'status':result.status,'intent':result.intent,'human_handoff':result.human_handoff})
        for evidence in result.evidence:
            with st.expander(f'依据：{evidence.title} · {evidence.source_name}'):
                st.write(evidence.text)
                st.caption(f'{evidence.source_id} · 原文行 {evidence.line_start}–{evidence.line_end} · {evidence.version_id}')
                if evidence.original_uri:
                    st.caption('原文件：'+evidence.original_uri+'；位置：'+str(evidence.original_location))
        if result.execution:
            with st.expander('执行过程与用量'):
                st.json(result.execution)
        st.caption('流程事件：'+' → '.join(result.events))
        if result.facts:
            with st.expander('结构化制度事实'):
                st.json(result.facts)
        if result.rule_judgments:
            st.write('规则解释：'+'；'.join(result.rule_judgments))
        for limitation in result.limitations:
            st.info(limitation)
        if result.exception_evaluations:
            with st.expander('例外条件核对结果'):
                status_labels={'conditions_met':'满足已知条件，仍保留审核要求',
                    'not_applicable':'不满足例外条件','needs_confirmation':'条件尚未补齐',
                    'manual_confirmation':'仍需人工确认'}
                for evaluation in result.exception_evaluations:
                    st.write(evaluation['condition']+'：'+status_labels[evaluation['status']])
                    if evaluation['missing_conditions']:st.write('待补充：'+'、'.join(evaluation['missing_conditions']))
                    if evaluation['failed_conditions']:st.write('不满足：'+'、'.join(evaluation['failed_conditions']))
                    if evaluation['undefined_fields']:st.write('制度未明确：'+'、'.join(evaluation['undefined_fields']))
                    if evaluation['retained_requirements']:st.write('仍需遵守：'+'、'.join(evaluation['retained_requirements']))
        with st.expander('查询计划'):
            st.json(result.query_plan)
        if result.relationship_paths:
            st.subheader('条款关系路径')
            st.dataframe(result.relationship_paths,use_container_width=True)
    except Exception:
        st.error('本次查询未完成，请检查数据库连接或新建会话后重试。')
if principal:
    turns=session_store().history(st.session_state.conversation,principal)
    if turns:
        with st.expander('当前会话记录',expanded=True):
            for turn in turns:
                st.write('用户：'+turn['question'])
                st.write('系统：'+turn['answer'])
with st.expander('制度版本比较'):
    matter=st.selectbox('业务事项',['采购','合同签署','费用报销','采购付款','供应商准入'])
    before=st.date_input('比较起始日期',value=date(2025,12,31))
    after=st.date_input('比较结束日期',value=date(2026,1,1))
    if st.button('比较版本'):
        try:
            result=compare_versions(CompareRequest(matter=matter,before=before,after=after),principal.role if principal else 'employee')
            st.write(result['status'])
            st.json(result)
        except Exception:
            st.error('比较失败，请确认日期顺序与数据库连接。')
render_admin(st,principal)
render_governance(st,principal,as_of)
