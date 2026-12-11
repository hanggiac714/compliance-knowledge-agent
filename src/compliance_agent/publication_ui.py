"""Admin-only two-person release confirmation and capability recovery UI."""
from fastapi import HTTPException
from . import governance_api as api
from .publication_workflow import ConfirmationRequest, ResumeRequest


def render_workflow(st, identity, principal):
    # Do not carry a recovery capability into another logged-in identity's view.
    if st.session_state.get('release-token-owner') != principal.subject:
        for key in list(st.session_state):
            if key.startswith('release-token-'):
                del st.session_state[key]
        st.session_state['release-token-owner'] = principal.subject
    try:
        if st.button('创建双人确认流程', key='begin-'+identity):
            result = api.begin_workflow(identity, principal)
            if result['recovery_token']:
                st.session_state['release-token-'+identity] = result['recovery_token']
                st.info('恢复凭证仅本次返回，请在本地妥善保存；重启后可由创建者轮换。')
        try:
            workflow = api.workflow_status(identity, principal)
        except HTTPException as error:
            if error.status_code == 404:
                return
            raise
        st.write('发布治理状态：'+workflow['state'])
        st.json(workflow)
        if workflow['state'] in {'awaiting_confirmations','ready'}:
            with st.expander('核对发布快照、影响与冲突依据'):
                st.json(api.review_package(identity,principal))
        st.caption('两个不同管理员确认；原条款审核者不能确认。确认理由需说明如何处理审核包中的影响与候选差异。')
        reason = st.text_area('发布核对理由', key='release-reason-'+identity)
        if workflow['state'] == 'awaiting_confirmations' and st.button('确认此发布快照', key='confirm-'+identity):
            api.confirm_workflow(identity, ConfirmationRequest(expected_revision=workflow['revision'], reason=reason), principal)
            st.success('确认已记录，请刷新查看或切换第二位确认人。')
        if workflow['creator'] == principal.subject and workflow['state'] in {'awaiting_confirmations','ready','publish_failed'}:
            if st.button('轮换恢复凭证', key='rotate-'+identity):
                result = api.rotate_workflow_token(identity, ConfirmationRequest(expected_revision=workflow['revision'], reason=reason), principal)
                st.session_state['release-token-'+identity] = result['recovery_token']
                st.success('旧凭证已失效，请妥善保存新凭证。')
        if workflow['creator'] == principal.subject and workflow['state'] in {'awaiting_confirmations','ready','publish_failed'}:
            if st.button('撤回此发布流程', key='withdraw-'+identity):
                api.withdraw_workflow(identity, ConfirmationRequest(expected_revision=workflow['revision'], reason=reason), principal)
                st.success('已撤回，不能再使用这份包发布。')
        if workflow['state'] in {'ready','publish_failed','publishing'}:
            token = st.text_input('发布恢复凭证', type='password', key='release-token-'+identity)
            if st.button('恢复并执行已确认发布', key='resume-'+identity):
                result = api.resume_workflow(identity, ResumeRequest(recovery_token=token), principal)
                from .knowledge_store import managed_mode
                st.success('正式发布事实已提交；请在知识同步面板核对图谱投影。' if managed_mode() else '已提交并保存发布回执。')
                st.json(result)
    except HTTPException as error:
        st.error('发布治理未完成：'+str(error.detail))
    except ValueError:
        st.error('请填写有效核对理由或恢复凭证。')
