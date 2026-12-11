"""Admin UI reconciles and requests rebuild, actual background worker consumes."""
import json
import os
from pathlib import Path
import time
from playwright.sync_api import sync_playwright,expect
from verify_clean_deployment import command,http
ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH',str(ROOT/'data/runtime/playwright-browsers'))
LABEL='访问凭证（留空仅查看普通员工制度；会话需登录）'
tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
_,before=http('/governance/knowledge/status',token=tokens['admin']);assert before['projection_ready']
with sync_playwright() as p:
    browser=p.chromium.launch();page=browser.new_page(viewport={'width':1500,'height':1200});page.set_default_timeout(30000)
    def settle():
        page.wait_for_timeout(300);page.get_by_test_id('stStatusWidget').wait_for(state='hidden',timeout=60000)
    def open_panel():
        box=page.get_by_text('知识正式版本与图谱同步',exact=True).locator('xpath=ancestor::details[1]')
        if box.get_attribute('open') is None:box.locator(':scope > summary').click()
    def login():
        page.goto('http://127.0.0.1:8518');field=page.get_by_label(LABEL);field.fill(tokens['admin']);field.press('Enter');settle();open_panel()
    login()
    expect(page.get_by_text('正式知识版本：'+str(before['revision']),exact=True)).to_be_visible()
    page.get_by_role('button',name='核对正式快照与图谱内容',exact=True).click();settle();open_panel()
    expect(page.get_by_text('本次快照、属性与关系对账一致。',exact=True)).to_be_visible()
    page.get_by_role('button',name='从正式快照重建图谱',exact=True).click();settle();open_panel()
    expect(page.get_by_text('重建期间暂停知识问答，后台完成后恢复。',exact=True)).to_be_visible()
    deadline=time.time()+90
    while time.time()<deadline:
        code,after=http('/governance/knowledge/status',token=tokens['admin'])
        if code==200 and after['projection_ready']:break
        time.sleep(.5)
    else:raise RuntimeError('background_projection_not_recovered')
    page.reload();settle()
    field=page.get_by_label(LABEL)
    if not field.input_value():field.fill(tokens['admin']);field.press('Enter');settle()
    open_panel()
    expect(page.get_by_text('图谱已确认版本：'+str(before['revision']),exact=True)).to_be_visible()
    page.get_by_text('正式知识版本：'+str(before['revision']),exact=True).scroll_into_view_if_needed()
    page.screenshot(path=str(ROOT/'reports/career-knowledge-browser.png'),mask=[page.get_by_label(LABEL)])
    browser.close()
code,reconciliation=http('/governance/knowledge/reconcile',token=tokens['admin'])
checks=dict(ui_formal_revision_visible=True,ui_reconciliation_passed=True,ui_rebuild_dispatched=True,
            background_worker_finished=after['projection_ready'] and after['revision']==before['revision'],
            content_after_rebuild_consistent=code==200 and reconciliation['consistent'])
report=dict(passed=all(checks.values()),checks=checks,revision=before['revision'],screenshot='career-knowledge-browser.png',scope='Actual browser and independently running projection-worker; no model or blind quality evaluation')
(ROOT/'reports/career-knowledge-browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report));assert report['passed']
