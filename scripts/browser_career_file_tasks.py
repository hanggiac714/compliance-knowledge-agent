"""Queued upload and durable stage/child visibility in actual Streamlit."""
import json
import os
from pathlib import Path
import uuid
from playwright.sync_api import sync_playwright, expect
from verify_clean_deployment import command
from verify_career_intake_live import request

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH', str(ROOT/'data/runtime/playwright-browsers'))
LABEL = '访问凭证（留空仅查看普通员工制度；会话需登录）'


def main():
    tokens = json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    live = json.loads((ROOT/'reports/career-file-worker-live.json').read_text(encoding='utf-8'))
    identity = uuid.uuid4().hex[:8]
    checks = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width':1500,'height':1200})
        page.set_default_timeout(20000)
        def settle():
            page.wait_for_timeout(300)
            page.get_by_test_id('stStatusWidget').wait_for(state='hidden',timeout=60000)
        def section(label='制度审核与发布管理'):
            element=page.get_by_text(label,exact=True).locator('xpath=ancestor::details[1]')
            if element.get_attribute('open') is None:element.locator(':scope > summary').click()
        def select(job):
            combo=page.get_by_role('combobox',name='选择文件解析任务',exact=True)
            combo.click();combo.fill(job)
            page.get_by_role('option',name=job,exact=True).click()
            settle();section();section('后台文件处理阶段')
            expect(page.get_by_role('combobox',name='选择文件解析任务',exact=True)).to_have_value(job)
        page.goto('http://127.0.0.1:8518')
        credential=page.get_by_label(LABEL);credential.fill(tokens['admin']);credential.press('Enter')
        settle();section();section('后台文件处理阶段');select(live['parent_id'])
        expect(page.get_by_text('文件阶段：解析完成，已生成子任务',exact=True)).to_be_visible()
        expect(page.get_by_text('已登记抽取子任务：2',exact=True)).to_be_visible()
        expect(page.get_by_role('button',name='下载待处理原文件',exact=True)).to_be_visible()
        checks['parsed_receipt_and_original_visible']=True
        page.get_by_text('已登记抽取子任务：2',exact=True).scroll_into_view_if_needed()
        page.screenshot(path=str(ROOT/'reports/career-file-tasks-browser.png'),mask=[page.get_by_label(LABEL)])
        page.get_by_label('制度ID',exact=True).fill('POL-UI-QUEUED-'+identity)
        page.get_by_label('版本ID',exact=True).fill('VER-UI-QUEUED-'+identity)
        page.get_by_role('textbox',name='业务事项',exact=True).fill('合成排队页面'+identity)
        page.locator('input[type=file]').set_input_files({'name':'queued-ui.txt','mimeType':'text/plain','buffer':b'Known synthetic queued upload.'})
        settle();section();page.get_by_text('queued-ui.txt',exact=True).wait_for(state='visible')
        page.wait_for_timeout(1500)
        page.get_by_text('解析完成后继续后台抽取（调用已配置模型）',exact=True).click()
        expect(page.get_by_label('解析完成后继续后台抽取（调用已配置模型）',exact=True)).not_to_be_checked()
        settle();section()
        page.get_by_role('button',name='排队后台处理此文件',exact=True).click();settle();section()
        code,listing=request('/admin/jobs',token=tokens['admin']);assert code==200
        matches=[]
        for row in listing['jobs']:
            if row.get('task_kind')!='file_parse':continue
            _,item=request('/admin/jobs/'+row['id'],token=tokens['admin'])
            if item['snapshot'].get('version',{}).get('id')=='VER-UI-QUEUED-'+identity:matches.append(item)
        assert len(matches)==1
        job=matches[0]['id']
        checks['ui_upload_persisted_before_parse']=matches[0]['state']=='queued' and matches[0]['attempts']==0
        checks['parse_only_choice_preserved']=matches[0]['snapshot']['extract_after_parse'] is False
        page.get_by_role('button',name='刷新任务列表',exact=True).click();settle();section();section('后台文件处理阶段');select(job)
        expect(page.get_by_text('文件阶段：等待解析',exact=True)).to_be_visible()
        page.get_by_label('取消文件解析的理由',exact=True).fill('合成页面验收后取消')
        page.get_by_role('button',name='取消此文件解析',exact=True).click();settle();section()
        page.get_by_role('button',name='刷新任务列表',exact=True).click();settle();section();section('后台文件处理阶段');select(job)
        expect(page.get_by_text('文件阶段：已取消',exact=True)).to_be_visible()
        checks['ui_cancel_stage_visible']=True
        page.get_by_text('文件阶段：已取消',exact=True).scroll_into_view_if_needed()
        page.screenshot(path=str(ROOT/'reports/career-file-cancel-browser.png'),mask=[page.get_by_label(LABEL)])
        browser.close()
    _,item=request('/admin/jobs/'+job,token=tokens['admin'])
    checks['cancelled_upload_no_children_or_model']=item['state']=='cancelled' and item['attempts']==0 and item['result'] is None
    report=dict(passed=all(checks.values()),checks=checks,parent_id=live['parent_id'],ui_upload_id=job,
                scope='Actual browser queued upload, receipt, cancellation; known synthetic sources, no independent quality claim')
    (ROOT/'reports/career-file-tasks-browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report));assert report['passed']


if __name__=='__main__':main()
