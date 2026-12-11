"""Actual admin dashboard, trace export and content-free download controls."""
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from verify_clean_deployment import command
ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH',str(ROOT/'data/runtime/playwright-browsers'))
LABEL='访问凭证（留空仅查看普通员工制度；会话需登录）'
tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
live=json.loads((ROOT/'reports/career-observability-live.json').read_text(encoding='utf-8'))
with sync_playwright() as p:
    browser=p.chromium.launch();page=browser.new_page(viewport={'width':1500,'height':1200});page.set_default_timeout(30000)
    def settle():
        page.wait_for_timeout(300);page.get_by_test_id('stStatusWidget').wait_for(state='hidden',timeout=60000)
    def section():
        box=page.get_by_text('运行追踪与成本台账',exact=True).locator('xpath=ancestor::details[1]')
        if box.get_attribute('open') is None:box.locator(':scope > summary').click()
    page.goto('http://127.0.0.1:8518');field=page.get_by_label(LABEL);field.fill(tokens['admin']);field.press('Enter');settle();section()
    page.get_by_role('button',name='查看运行指标与告警',exact=True).click();settle();section()
    expect(page.get_by_text('检测到本地运行告警，请按关联追踪定位。',exact=True)).to_be_visible()
    page.get_by_label('追踪ID',exact=True).fill(live['trace_id'])
    page.get_by_role('button',name='导出关联追踪',exact=True).click();settle();section()
    expect(page.get_by_role('button',name='下载追踪JSON',exact=True)).to_be_visible()
    page.get_by_role('button',name='下载追踪JSON',exact=True).scroll_into_view_if_needed()
    page.screenshot(path=str(ROOT/'reports/career-observability-browser.png'),mask=[page.get_by_label(LABEL)])
    browser.close()
report=dict(passed=True,checks=dict(actual_dashboard_alert_visible=True,trace_export_rendered=True,json_download_available=True),
    trace_id=live['trace_id'],scope='Actual Streamlit admin dashboard over persisted real trace; credentials masked, no independent business evaluation')
(ROOT/'reports/career-observability-browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report))
