"""Stage view for durable file parsing and its extraction children."""
from . import admin_api


def render_file_tasks(st,principal,records):
    files=[row for row in records if row.get('task_kind')=='file_parse']
    if not files:return
    with st.expander('后台文件处理阶段',expanded=True):
        st.dataframe(files,use_container_width=True)
        identity=st.selectbox('选择文件解析任务',[row['id'] for row in files],key='file-task-select')
        task=admin_api.job(identity,principal)
        labels={'queued':'等待解析','extracting':'解析进行中','parsed':'解析完成，已生成子任务','failed':'解析失败','cancelled':'已取消'}
        st.write('文件阶段：'+labels.get(task['state'],task['state']))
        st.caption('文件：'+task['snapshot']['filename']+' · 解析尝试 '+str(task['attempts'])+' / 3')
        try:
            name,raw=admin_api.source_bytes(identity,principal)
            st.download_button('下载待处理原文件',raw,file_name=name,key='queued-source-'+identity)
        except Exception:st.error('原文件完整性校验未通过，请检查来源。')
        if task.get('error_type'):
            codes={'pdf_scanned_or_empty_page_requires_ocr':'文件有扫描页或空白页，需要先OCR并核对。',
                   'invalid_docx_document':'DOCX文件损坏，请重新导出。','encrypted_pdf_requires_decryption':'请先解密PDF。'}
            st.warning(codes.get(task.get('error_code'),'处理失败：'+str(task['error_type'])))
        if task.get('result'):
            result=task['result'];children=result.get('child_jobs',[])
            st.write('已登记抽取子任务：'+str(len(children)))
            states={row['id']:row for row in records}
            st.dataframe([states.get(job,{'id':job,'state':'请刷新'}) for job in children[:40]],use_container_width=True)
            if len(children)>40:st.caption('页面显示前40条，全部子任务仍保存在任务记录中。')
            for warning in result.get('warnings',[]):
                st.info({'pdf_layout_and_tables_require_manual_review':'PDF页内文字已归一化；请下载原件核对表格和阅读顺序。',
                         'table_cells_preserved_requires_manual_semantic_review':'表格按行保留，审核时需核对列含义。'}.get(warning,warning))
        if principal.role=='admin' and task['state'] in {'queued','failed','extracting'}:
            reason=st.text_input('取消文件解析的理由',key='file-cancel-reason-'+identity)
            if st.button('取消此文件解析',key='file-cancel-'+identity):
                try:
                    st.json(admin_api.cancel_job(identity,admin_api.CancelRequest(reason=reason),principal))
                    st.success('取消已登记，刷新查看最终状态。')
                except Exception:st.error('取消失败，请核对理由和当前阶段。')
        if principal.role=='admin' and task['state'] in {'failed','cancelled'} and task['attempts']<3:
            if st.button('重试此文件解析',key='file-retry-'+identity):
                try:st.json(admin_api.retry(identity,principal))
                except Exception:st.error('当前任务无法重试，请核对状态和次数。')
        with st.expander('文件处理事件',expanded=False):
            st.json(admin_api.history(identity,principal))
