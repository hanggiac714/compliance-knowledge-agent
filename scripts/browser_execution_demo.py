"""Real Streamlit accounting presentation with the real configured backend."""
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH',str(ROOT/'data/runtime/playwright-browsers'))
with sync_playwright() as p:
 browser=p.chromium.launch()
 page=browser.new_page(viewport={'width':1450,'height':1100})
 page.goto('http://127.0.0.1:8518')
 page.get_by_label('请输入制度问题').fill('采购付款前需要哪些前置条件？')
 page.get_by_role('button',name='查询',exact=True).click()
 label=page.get_by_text('执行过程与用量',exact=True)
 expect(label).to_be_visible(timeout=60000)
 section=label.locator('xpath=ancestor::details[1]')
 section.locator(':scope > summary').click()
 expect(section.get_by_text('execution_id',exact=False)).to_be_visible()
 screenshot=ROOT/'reports/advanced-execution-browser.png'
 page.screenshot(path=str(screenshot),full_page=True,mask=[page.get_by_label('访问凭证（留空仅查看普通员工制度；会话需登录）')])
 text=section.inner_text()
 checks={key:key in text for key in ['execution_id','duration_ms','model_calls','tool_calls','evidence_bytes','model_usage','unknown_not_priced']}
 report={'passed':all(checks.values()),'checks':checks,'screenshot':screenshot.name,'scope':'known synthetic real UI query, not blinded evaluation'}
 (ROOT/'reports/advanced-execution-browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps(report))
 browser.close()
 assert report['passed']
