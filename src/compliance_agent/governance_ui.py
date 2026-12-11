"""Governance views call the same authorized services as HTTP endpoints."""
from fastapi import HTTPException
from . import governance_api as api
from .governance import ImpactRequest, ConflictScanRequest
from .governance_store import DecisionRequest


def render_governance(st, principal, as_of):
    if principal is None or principal.role not in {'compliance', 'admin'}:
        return
    from .knowledge_ui import render_knowledge
    render_knowledge(st,principal)
    from .operations_ui import render_operations
    render_operations(st,principal)
    if principal.role == 'admin':
        with st.expander('发布治理流程恢复'):
            st.caption('粘贴审核包ID查看状态；恢复凭证仅在执行或轮换时使用，不会保存明文。')
            identity = st.text_input('待恢复发布审核包ID', key='workflow-restore-id')
            if identity:
                from .publication_ui import render_workflow
                # Separate pages must not render duplicate widget keys for one package.
                selected = [value for key, value in st.session_state.items() if key.startswith('package-input-')]
                if identity in selected:
                    st.info('当前包已在审核任务面板打开，请在那里操作。')
                else:
                    render_workflow(st, identity, principal)
    with st.expander('制度变更影响分析'):
        st.caption('选择拟变更条款，反向追踪可见的制度依赖；结果提示复核范围，不修改制度或执行业务。')
        if st.checkbox('加载可见条款', key='load-impact-catalogue'):
            try:
                rows = api.catalogue(as_of, principal)['clauses']
                ids = [row['id'] for row in rows]
                labels = {row['id']: row['title']+' · '+row['id'] for row in rows}
                if ids:
                    identity = st.selectbox('拟变更条款', ids, format_func=labels.get)
                    depth = st.slider('影响追踪最大深度', 1, 8, 4)
                    if st.button('分析下游影响'):
                        result = api.impact(ImpactRequest(clause_id=identity, as_of=as_of, max_depth=depth), principal)
                        st.write('分析状态：'+result['status'])
                        st.json(result)
                        if not result['complete']:
                            st.warning('已达到限制，当前结果不完整：'+', '.join(result['limits_reached']))
                else:
                    st.info('当前日期没有可见的已发布条款。')
            except HTTPException as error:
                st.error('影响分析未完成：'+str(error.detail))
    with st.expander('制度冲突候选与人工裁决'):
        st.caption('扫描金额和适用范围存在交集的审批差异；候选不是已确认冲突，裁决不自动修改问答或发布。')
        try:
            if st.button('扫描并登记冲突候选'):
                result = api.scan(ConflictScanRequest(as_of=as_of), principal)
                st.write('扫描状态：'+result['status']+'；候选数：'+str(len(result['candidates'])))
                st.json(result)
            rows = api.cases(as_of, principal)['cases']
            if rows:
                identity = st.selectbox('待核对的治理记录', [row['id'] for row in rows])
                item = api.case(identity, as_of, principal)
                st.write('治理状态：'+item['state'])
                st.json(item)
                if item['state'] == 'pending_review':
                    labels = {'confirmed_conflict': '确认冲突', 'compatible': '可以并存', 'needs_revision': '需要修订或补充条件'}
                    decision = st.selectbox('人工裁决结论', list(labels), format_func=labels.get)
                    reason = st.text_area('裁决理由（至少5个字符）')
                    if st.button('记录人工裁决'):
                        request = DecisionRequest(expected_revision=item['revision'], decision=decision, reason=reason)
                        api.decide(identity, request, as_of, principal)
                        st.success('人工裁决已记录，未自动修改制度或发布。')
            else:
                st.info('当前日期和身份下暂无治理记录。')
        except HTTPException as error:
            st.error('治理操作未完成：'+str(error.detail))
        except ValueError:
            st.error('请填写至少5个有效字符的裁决理由。')
