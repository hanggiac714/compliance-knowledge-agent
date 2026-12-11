"""Actual UI reads a file task created by the separate PostgreSQL API process."""
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from verify_clean_deployment import command
ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH',str(ROOT/'data/runtime/playwright-browsers'))
LABEL='访问凭证（留空仅查看普通员工制度；会话需登录）'
tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
live=json.loads((ROOT/'reports/career-shared-state.json').read_text(encoding='utf-8'))
with sync_playwright() as p:
    browser=p.chromium.launch();page=browser.new_page(viewport={'width':1500,'height':1200})
    page.set_default_timeout(20000)
    def settle():
        page.wait_for_timeout(300);page.get_by_test_id('stStatusWidget').wait_for(state='hidden',timeout=60000)
    def section(label):
        box=page.get_by_text(label,exact=True).locator('xpath=ancestor::details[1]')
        if box.get_attribute('open') is None:box.locator(':scope > summary').click()
    page.goto('http://127.0.0.1:8518');field=page.get_by_label(LABEL);field.fill(tokens['admin']);field.press('Enter')
    settle();section('制度审核与发布管理');section('后台文件处理阶段')
    combo=page.get_by_role('combobox',name='选择文件解析任务',exact=True);combo.click();combo.fill(live['parent_id'])
    page.get_by_role('option',name=live['parent_id'],exact=True).click();settle()
    section('制度审核与发布管理');section('后台文件处理阶段')
    expect(page.get_by_role('combobox',name='选择文件解析任务',exact=True)).to_have_value(live['parent_id'])
    expect(page.get_by_text('文件阶段：解析完成，已生成子任务',exact=True)).to_be_visible()
    expect(page.get_by_text('已登记抽取子任务：1',exact=True)).to_be_visible()
    expect(page.get_by_role('button',name='下载待处理原文件',exact=True)).to_be_visible()
    page.get_by_text('文件阶段：解析完成，已生成子任务',exact=True).scroll_into_view_if_needed()
    page.screenshot(path=str(ROOT/'reports/career-shared-state-browser.png'),mask=[page.get_by_label(LABEL)])
    browser.close()
report=dict(passed=True,checks=dict(ui_sees_separate_api_pg_task=True,durable_receipt_visible=True,original_download_available=True),scope='Actual Streamlit reads shared PostgreSQL task created by separate API; masked screenshot; no model call')
(ROOT/'reports/career-shared-state-browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report))
