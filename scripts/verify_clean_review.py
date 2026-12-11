"""Run INSIDE clean API container. AppTest + real Neo4j; fixture extraction only."""
import json
import os
import uuid
from datetime import date
from pathlib import Path
from streamlit.testing.v1 import AppTest
from compliance_agent.settings import ROOT
from compliance_agent import admin_api


def main():
    raise SystemExit('Historical midlevel verification: use scripts/verify_career_demo.py and scripts/browser_career_intake.py for current governed release. Frozen legacy evidence remains archived.')
    os.environ['COMPLIANCE_PLANNER_MODE']='lexical'
    if any(row['state']=='queued' for row in admin_api.queue().list_jobs()):
        raise RuntimeError('other_queued_jobs_present_stop_fixture_processing')
    credentials=json.loads((ROOT/'data/runtime/access-tokens.local.json').read_text())
    checks={}
    identity=uuid.uuid4().hex[:10]
    matter='容器演示申请'+identity
    at=AppTest.from_file(str(ROOT/'app.py'),default_timeout=30).run()
    def field(kind,label):
        return next(widget for widget in getattr(at,kind) if widget.label==label)
    def click(label):
        field('button',label).click().run()
        assert not at.exception, 'streamlit_application_error'
    def login(role):
        field('text_input','访问凭证（留空仅查看普通员工制度；会话需登录）').set_value(credentials[role]).run()
        assert not at.exception, 'streamlit_identity_error'
    login('admin')
    source='# 容器界面演示合成制度\n\n## 申请材料\n\n'+matter+'需提交容器演示申请表。\n'
    field('text_area','制度原文').set_value(source)
    field('text_input','制度ID').set_value('POL-CLEAN-UI-'+identity)
    field('text_input','版本ID').set_value('VER-CLEAN-UI-'+identity)
    field('text_input','业务事项').set_value(matter)
    field('date_input','新版本生效日期').set_value(date(2026,1,1))
    click('登记抽取任务')
    q=admin_api.queue()
    jobs=[row for row in q.list_jobs() if q.get(row['id'])['snapshot']['clauses'][0]['applies_to']==[matter]]
    assert len(jobs)==1
    job=jobs[0]['id']
    checks['ui_intake_persisted']=q.get(job)['state']=='queued'
    # Feed only this just-created synthetic job; never consume other queued tasks.
    if any(row['state']=='queued' and row['id']!=job for row in q.list_jobs()):
        raise RuntimeError('other_queued_jobs_present_stop_fixture_processing')
    q.process(lambda text:{'facts':[{'kind':'material','value':'不存在材料','quote':'不存在材料'}]},limit=1)
    at.run();field('selectbox','选择审核任务').select(job).run()
    click('回放此抽取结果')
    checks['ui_rejected_attempt_replayed']=any('quote_not_in_source' in str(item.value) for item in at.json)
    click('重新排队（保留旧记录）')
    checks['ui_retry_queued']=q.get(job)['state']=='queued'
    q.process(lambda text:{'facts':[{'kind':'material','value':'容器演示申请表','quote':'需提交容器演示申请表'}]},limit=1)
    at.run()
    login('compliance')
    checks['compliance_cannot_publish']=all(widget.label!='发布已审核条款到Neo4j' for widget in at.button)
    field('selectbox','选择审核任务').select(job).run()
    field('selectbox','选择抽取尝试').select(1).run()
    click('回放此抽取结果')
    checks['old_rejected_attempt_retained']=any('quote_not_in_source' in str(item.value) for item in at.json)
    click('批准此条款')
    checks['ui_approval_recorded']=q.get(job)['state']=='approved'
    login('admin')
    field('selectbox','选择审核任务').select(job).run()
    click('发布已审核条款到Neo4j')
    checks['ui_publish_committed']=q.get(job)['state']=='published'
    login('employee')
    checks['employee_admin_controls_hidden']=all(widget.label!='选择审核任务' for widget in at.selectbox)
    field('date_input','制度适用日期').set_value(date(2026,6,1))
    field('text_area','请输入制度问题').set_value(matter+'需要哪些材料？')
    click('查询')
    checks['published_policy_queryable']=any('容器演示申请表' in widget.value for widget in at.subheader)
    history=q.history(job)
    checks['attempt_history_preserved']=[row['state'] for row in history['attempts']]==['rejected','pending_review']
    checks['reviewer_from_authenticated_identity']=q.get(job)['reviewer']=='clean-compliance'
    report={'passed':all(checks.values()),'checks':checks,'job_id':job,
        'planner':'lexical_for_fixture_verification',
        'environment':'clean Linux container + actual independent Neo4j + Streamlit AppTest',
        'extraction':'explicit_fixture_not_real_model',
        'reviewer':'scripted_authenticated_UI_review_of_synthetic_fixture_not_human_quality_evaluation',
        'limitations':['No real browser or screenshot evidence.','No real provider extraction.'],
        'events':[row['event'] for row in history['events']]}
    (ROOT/'reports/clean-review.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))
    if not report['passed']:raise SystemExit(1)


if __name__=='__main__':main()
