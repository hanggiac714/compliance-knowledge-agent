"""Known synthetic file intake in actual Streamlit, credentials masked."""
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from verify_clean_deployment import command

ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH',str(ROOT/'data/runtime/playwright-browsers'))
LABEL='访问凭证（留空仅查看普通员工制度；会话需登录）'


def main():
    tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    checks={}
    with sync_playwright() as p:
        browser=p.chromium.launch();page=browser.new_page(viewport={'width':1500,'height':1200})
        page.set_default_timeout(20000)
        def settle():
            page.wait_for_timeout(300)
            page.get_by_test_id('stStatusWidget').wait_for(state='hidden',timeout=60000)
        def open_admin():
            box=page.get_by_text('制度审核与发布管理',exact=True).locator('xpath=ancestor::details[1]')
            if box.get_attribute('open') is None:box.locator(':scope > summary').click()
        page.goto('http://127.0.0.1:8518')
        field=page.get_by_label(LABEL);field.fill(tokens['admin']);field.press('Enter');settle();open_admin()
        page.get_by_label('制度ID',exact=True).fill('POL-CAREER-UI-FILE')
        page.get_by_label('版本ID',exact=True).fill('VER-CAREER-UI-FILE')
        page.get_by_role('textbox',name='业务事项',exact=True).fill('合成页面文件导入')
        page.locator('input[type=file]').set_input_files(str(ROOT/'data/eval/career-v1/documents/CAREER-007.docx'))
        settle();open_admin()
        page.get_by_text('CAREER-007.docx',exact=True).wait_for(state='visible',timeout=30000)
        page.wait_for_timeout(1500)
        open_admin()
        page.screenshot(path=str(ROOT/'data/runtime/career-upload-diagnostic.png'),full_page=True,mask=[page.get_by_label(LABEL)])
        (ROOT/'data/runtime/career-upload-diagnostic.txt').write_text(page.locator('body').inner_text(),encoding='utf-8')
        page.get_by_role('button',name='上传文件并登记审核任务',exact=True).click();settle();open_admin()
        expect(page.get_by_text('queued',exact=False).last).to_be_visible()
        checks['real_ui_upload_returns_queued']=True
        expect(page.get_by_text('DOCX表格按行保留，表头与单元格含义须人工核对。',exact=True)).to_be_visible()
        checks['table_review_warning_visible']=True
        page.get_by_text('DOCX表格按行保留，表头与单元格含义须人工核对。',exact=True).scroll_into_view_if_needed()
        page.screenshot(path=str(ROOT/'reports/career-file-upload-browser.png'),mask=[page.get_by_label(LABEL)])
        evidence=json.loads((ROOT/'reports/career-file-intake-live.json').read_text(encoding='utf-8'))
        job=evidence['rows'][1]['jobs'][0]
        page.get_by_role('button',name='刷新任务列表',exact=True).click();settle();open_admin()
        combo=page.get_by_role('combobox',name='选择审核任务',exact=True)
        combo.click();combo.fill(job)
        page.get_by_role('option',name=job,exact=True).click();settle();open_admin()
        expect(page.get_by_role('combobox',name='选择审核任务',exact=True)).to_have_value(job)
        expect(page.get_by_role('button',name='下载归档原文件核对',exact=True)).to_be_visible()
        checks['archived_original_download_available']=True
        checks['selected_uploaded_job_matches']=page.get_by_role('combobox',name='选择审核任务',exact=True).input_value()==job
        output=ROOT/'reports/career-file-intake-browser.png'
        page.get_by_role('button',name='下载归档原文件核对',exact=True).scroll_into_view_if_needed()
        page.screenshot(path=str(output),mask=[page.get_by_label(LABEL)])
        browser.close()
    report=dict(passed=all(checks.values()),checks=checks,screenshot=output.name,scope='known synthetic file UI; not model or independent human evaluation')
    (ROOT/'reports/career-file-intake-browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report));assert report['passed']


if __name__=='__main__':main()
