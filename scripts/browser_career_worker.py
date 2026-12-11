"""Actual UI dispatch/cancellation of one known synthetic task, no model call."""
import json
import os
from pathlib import Path
import uuid
from playwright.sync_api import sync_playwright,expect
from verify_clean_deployment import command
from verify_career_intake_live import request

ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH',str(ROOT/'data/runtime/playwright-browsers'))
LABEL='访问凭证（留空仅查看普通员工制度；会话需登录）'


def main():
    tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    identity=uuid.uuid4().hex[:8];matter='取消页面演示'+identity
    code,created=request('/admin/intake',dict(text='## 合成任务\n'+matter+'需提交申请表。',policy_id='POL-CANCEL-'+identity,
        version_id='VER-CANCEL-'+identity,effective_from='2026-01-01',matter=matter),tokens['admin']);assert code==200
    job=created['jobs'][0]
    with sync_playwright() as p:
        browser=p.chromium.launch();page=browser.new_page(viewport={'width':1500,'height':1200});page.set_default_timeout(20000)
        def settle():
            page.wait_for_timeout(300);page.get_by_test_id('stStatusWidget').wait_for(state='hidden',timeout=60000)
        def section():
            element=page.get_by_text('制度审核与发布管理',exact=True).locator('xpath=ancestor::details[1]')
            if element.get_attribute('open') is None:element.locator(':scope > summary').click()
        def select():
            combo=page.get_by_role('combobox',name='选择审核任务',exact=True)
            combo.click();combo.fill(job);page.get_by_role('option',name=job,exact=True).click();settle();section()
        page.goto('http://127.0.0.1:8518');field=page.get_by_label(LABEL);field.fill(tokens['admin']);field.press('Enter');settle();section();select()
        page.get_by_role('button',name='派发选中任务给后台工作者',exact=True).click();settle();section()
        page.get_by_label('取消抽取的理由',exact=True).fill('页面合成取消验收')
        page.get_by_role('button',name='请求取消选中抽取任务',exact=True).click();settle();section()
        page.get_by_role('button',name='刷新任务列表',exact=True).click();settle();section();select()
        expect(page.get_by_text('任务状态：cancelled',exact=True)).to_be_visible()
        expect(page.get_by_text('取消已完成，未保存候选或发布知识。',exact=True)).to_be_visible()
        page.get_by_text('任务状态：cancelled',exact=True).scroll_into_view_if_needed()
        page.screenshot(path=str(ROOT/'reports/career-worker-browser.png'),mask=[page.get_by_label(LABEL)])
        browser.close()
    code,item=request('/admin/jobs/'+job,token=tokens['admin'])
    checks=dict(ui_cancelled_persisted=code==200 and item['state']=='cancelled',explicit_dispatch=item['managed']==1,
                no_model_attempt=item['attempts']==0,no_result_or_publish=item['result'] is None and item['published'] is None,
                reason_preserved=item['cancel_reason']=='页面合成取消验收')
    report=dict(passed=all(checks.values()),checks=checks,job_id=job,screenshot='career-worker-browser.png',scope='real UI with one known synthetic cancellation; no model-quality claim')
    (ROOT/'reports/career-worker-browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report));assert report['passed']


if __name__=='__main__':main()
