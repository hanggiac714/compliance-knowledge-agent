"""Streamlit review UI using the same trusted service and identity checks."""
import json
from datetime import date
from . import admin_api
from .contracts import Clause


def render_admin(st,principal):
    if principal is None or principal.role not in {'compliance','admin'}:
        return
    with st.expander('制度审核与发布管理'):
        if st.button('刷新任务列表'):
            st.session_state.pop('review-job',None)
        all_records=admin_api.jobs(principal)['jobs']
        from .file_task_ui import render_file_tasks
        render_file_tasks(st,principal,all_records)
        records=[row for row in all_records if row.get('task_kind')!='file_parse']
        if records:
            st.dataframe(records,use_container_width=True)
            choices=[r['id'] for r in records]
            job_id=st.selectbox('选择审核任务',choices)
            item=admin_api.job(job_id,principal)
            st.write('任务状态：'+item['state'])
            if principal.role=='admin' and item['state']=='queued' and st.button('派发选中任务给后台工作者',key='dispatch-'+job_id):
                try:st.json(admin_api.dispatch_job(job_id,principal))
                except Exception:st.error('派发失败，请刷新任务状态。')
            if principal.role=='admin' and item['state'] in {'queued','failed','extracting'}:
                cancel_reason=st.text_input('取消抽取的理由',key='cancel-reason-'+job_id)
                if st.button('请求取消选中抽取任务',key='cancel-'+job_id):
                    try:st.json(admin_api.cancel_job(job_id,admin_api.CancelRequest(reason=cancel_reason),principal))
                    except Exception:st.error('取消失败，请核对理由及任务状态。')
            if item.get('managed'):
                st.caption('后台任务 · 尝试 '+str(item['attempts'])+' / 3 · 下一次可重试时间戳 '+str(item.get('next_attempt_at',0)))
            if item.get('cancel_requested'):
                st.info('取消已完成，未保存候选或发布知识。' if item['state']=='cancelled' else '取消已登记；等待阻塞模型调用结束后丢弃候选。')
            with st.expander('任务历史与抽取回放'):
                history=admin_api.history(job_id,principal)
                st.caption('抽取已尝试 '+str(item['attempts'])+' / 3 次；回放只核对旧结果，不重新调用模型或发布条款。')
                if history['events']:st.dataframe(history['events'],use_container_width=True)
                if history['attempts']:
                    st.dataframe(history['attempts'],use_container_width=True)
                    attempt=st.selectbox('选择抽取尝试',[r['attempt'] for r in history['attempts']],key='replay-attempt-'+job_id)
                    if st.button('回放此抽取结果',key='replay-'+job_id):
                        try:st.json(admin_api.replay(job_id,attempt,principal))
                        except Exception:st.info('此次尝试未保存可回放的抽取结果；请查看错误类型。')
            source=item['snapshot']['clauses'][0]
            st.write('原文：'+source['text'])
            st.caption('原文位置：'+str(source['location']))
            try:
                filename,raw_source=admin_api.source_bytes(job_id,principal)
                st.download_button('下载归档原文件核对',data=raw_source,file_name=filename,mime='application/octet-stream',key='source-'+job_id)
            except Exception:
                st.error('原文件完整性校验未通过或不可读取，请先排查来源。')
            if item.get('result'):
                st.json(item['result']['payload'])
                for warning in item['result'].get('review_warnings',[]):st.warning(warning)
            if item['state']=='pending_review' and item.get('result'):
                candidate=item['result'].get('candidate',{})
                reviewed=st.text_area('审核条款（请核对每个字段与原文）',json.dumps(candidate,ensure_ascii=False,indent=2),key='review-'+job_id)
                correction_reason=st.text_input('修改候选字段的理由（有修改时必填）',key='correction-'+job_id)
                if st.button('批准此条款'):
                    try:
                        admin_api.approve(job_id,admin_api.ReviewRequest(clause=Clause.model_validate_json(reviewed),reason=correction_reason),principal)
                        st.success('审核已记录，可刷新查看。')
                    except Exception:st.error('审核失败，请检查字段、原文与任务状态。')
                if st.button('拒绝此条款'):
                    try:
                        admin_api.reject(job_id,principal)
                        st.success('已拒绝，可刷新查看。')
                    except Exception:st.error('操作失败，请刷新任务。')
            if item['state'] in {'failed','rejected'} and item['attempts']>=3:
                st.info('已达到三次抽取上限，请核对原文与配置后创建修正任务。')
            if item['state'] in {'failed','rejected'} and item['attempts']<3 and st.button('重新排队（保留旧记录）'):
                try:
                    admin_api.retry(job_id,principal)
                    st.success('已重新排队。')
                except Exception:st.error('无法重试，可能已耗尽次数或状态变化。')
            if principal.role=='admin' and item['state'] in {'approved','publish_failed'}:
                from . import governance_api
                st.caption('先生成并核对审核包，再由两个不同管理员确认；恢复发布时会重新校验图谱快照。')
                review_date=st.date_input('发布治理分析日期',value=date.today(),key='review-date-'+job_id)
                if st.button('生成发布前审核包',key='package-'+job_id):
                    try:
                        package=governance_api.prepare_package(job_id,governance_api.PackageRequest(as_of=review_date),principal)
                        st.session_state['package-id-'+job_id]=package['id']
                        st.session_state['package-input-'+job_id]=package['id']
                        st.json(package)
                    except Exception:
                        st.error('审核包生成失败，请检查来源、生效日期、任务状态或图谱可用性。')
                package_id=st.session_state.get('package-id-'+job_id)
                package_id=st.text_input('发布审核包ID（可粘贴恢复）',value=package_id or '',key='package-input-'+job_id)
                if package_id and st.button('重新核对已保存审核包',key='verify-package-'+job_id):
                    try:
                        st.json(governance_api.review_package(package_id,principal))
                    except Exception:
                        st.error('审核包已失效或无法读取，请重新生成并核对。')
                if package_id:
                    from .publication_ui import render_workflow
                    render_workflow(st,package_id,principal)
        else:st.info('暂无抽取任务。')
        if principal.role=='admin':
            st.write('新增合成制度（Markdown，使用二级标题拆分条款）')
            raw=st.text_area('制度原文',key='intake-text')
            policy=st.text_input('制度ID',key='intake-policy')
            version=st.text_input('版本ID',key='intake-version')
            effective=st.date_input('新版本生效日期',date.today(),key='intake-date')
            matter=st.text_input('业务事项',key='intake-matter')
            roles=st.multiselect('允许查看的角色',['employee','compliance'],default=['employee','compliance'])
            file=st.file_uploader('或上传制度文件（UTF-8文本、文本型PDF、DOCX；最大2MiB）',type=['md','txt','pdf','docx'],key='intake-file')
            if file is not None:
                auto_extract=st.checkbox('解析完成后继续后台抽取（调用已配置模型）',value=True,key='file-auto-extract')
                if st.button('排队后台处理此文件',type='primary',key='enqueue-file'):
                    import base64
                    try:
                        request=admin_api.QueuedFileRequest(filename=file.name,content_base64=base64.b64encode(file.getvalue()).decode(),
                            policy_id=policy,version_id=version,effective_from=effective,matter=matter,
                            allowed_roles=roles,extract_after_parse=auto_extract)
                        st.json(admin_api.queue_file(request,principal))
                        st.success('文件已排队，可刷新查看文件阶段；抽取结果仍需人工审核。')
                    except Exception:st.error('排队失败，请核对文件格式、大小及制度登记信息。')
            if file is not None and st.button('上传文件并登记审核任务'):
                import base64
                try:
                    request=admin_api.FileIntakeRequest(filename=file.name,content_base64=base64.b64encode(file.getvalue()).decode(),
                        policy_id=policy,version_id=version,effective_from=effective,matter=matter,allowed_roles=roles)
                    result=admin_api.intake_file(request,principal)
                    st.json(result)
                    for warning in result['warnings']:
                        st.warning({'pdf_layout_and_tables_require_manual_review':'PDF已按页提取文字；阅读顺序和表格含义须对照原件人工核对。',
                            'table_cells_preserved_requires_manual_semantic_review':'DOCX表格按行保留，表头与单元格含义须人工核对。',
                            'headers_footers_not_policy_body_manual_review':'页眉页脚未当作正文，请检查是否有业务信息。'}.get(warning,warning))
                except Exception as error:
                    detail=getattr(error,'detail',None)
                    messages={'pdf_scanned_or_empty_page_requires_ocr':'含扫描页或无可读文字的页面，请先OCR并人工核对。',
                              'docx_images_require_manual_review':'DOCX包含图片，需先核对图片中的制度文字。',
                              'encrypted_pdf_requires_decryption':'请先解密PDF，再上传。'}
                    st.error(messages.get(detail,'文件登记失败，请检查格式、文件大小、生效信息及原文完整性。'))
            if st.button('登记抽取任务'):
                try:
                    request=admin_api.IntakeRequest(text=raw,policy_id=policy,version_id=version,
                        effective_from=effective,matter=matter,allowed_roles=roles)
                    st.json(admin_api.intake(request,principal))
                except Exception:st.error('登记失败，请检查必填字段、Markdown标题与生效日期。')
            if records and st.button('调用模型处理选中的排队任务'):
                try:st.json(admin_api.process_job(job_id,principal))
                except Exception:st.error('无法抽取：请检查本项目模型配置与任务状态。')
