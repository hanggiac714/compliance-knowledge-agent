"""Admin-only desired/projected status, explicit repair and latest withdrawal."""
from fastapi import HTTPException
from . import governance_api as api
from .knowledge_store import managed_mode


def render_knowledge(st,principal):
    if principal.role!='admin' or not managed_mode():return
    with st.expander('知识正式版本与图谱同步',expanded=False):
        try:
            status=api.knowledge_status(principal)
            st.write('正式知识版本：'+str(status['revision']))
            st.write('图谱已确认版本：'+str(status['projected_revision']))
            if status['projection_ready']:st.success('版本记录已同步；问答仍会核对图谱标记及证据内容。')
            else:st.warning('图谱待同步，问答暂不使用旧版本依据。')
            st.dataframe(status['tasks'],use_container_width=True)
            if st.button('核对正式快照与图谱内容',key='knowledge-reconcile'):
                result=api.reconcile_knowledge(principal);st.json(result)
                if result['consistent']:st.success('本次快照、属性与关系对账一致。')
                else:st.error('检测到派生数据差异，请核对后发起重建。')
            if st.button('处理一次待同步任务',key='knowledge-process'):
                st.json(api.run_projection(principal));st.info('操作已返回，请刷新状态。')
            if st.button('从正式快照重建图谱',key='knowledge-rebuild'):
                st.json(api.rebuild_projection(principal));st.warning('重建期间暂停知识问答，后台完成后恢复。')
            st.caption('撤回仅支持当前最新发布，由原流程创建者操作；保留原审核和发布回执，生成新版本恢复到该次发布之前。较早发布需另建修订包。')
            identity=st.text_input('待撤回的正式发布审核包ID',key='knowledge-withdraw-id')
            reason=st.text_input('正式知识撤回理由',key='knowledge-withdraw-reason')
            if st.button('撤回最新正式发布',key='knowledge-withdraw'):
                st.json(api.withdraw_knowledge(identity,api.KnowledgeWithdrawal(expected_revision=status['revision'],reason=reason),principal))
                st.warning('撤回事实已记录；图谱同步完成前，问答将暂时不可用。')
        except HTTPException as error:st.error('知识同步操作未完成：'+str(error.detail))
        except ValueError:st.error('请填写有效发布ID与撤回理由。')
