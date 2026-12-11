from fastapi import HTTPException
from . import admin_api
from .observability import enabled


def render_operations(st,principal):
    if principal.role!='admin' or not enabled():return
    with st.expander('运行追踪与成本台账'):
        st.caption('仅显示调用、任务及耗时元数据。未知费用不计入已计算小计；价格需按本项目配置身份和生效日期填写。')
        if st.button('查看运行指标与告警',key='operations-metrics'):
            try:
                result=admin_api.operational_metrics(principal)
                st.json(result)
                if result['alerts']:st.warning('检测到本地运行告警，请按关联追踪定位。')
                else:st.info('当前窗口未触发已配置的本地告警。')
            except HTTPException:st.error('运行指标暂不可用。')
        identity=st.text_input('追踪ID',key='operations-trace-id')
        if st.button('导出关联追踪',key='operations-trace-export'):
            try:
                result=admin_api.operational_trace(identity,principal);st.json(result)
                import json
                st.download_button('下载追踪JSON',json.dumps(result,ensure_ascii=False,indent=2),file_name='trace-'+identity+'.json',key='trace-download')
            except HTTPException:st.error('追踪ID无效或记录不可用。')
