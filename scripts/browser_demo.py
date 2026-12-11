"""Real Chromium + live Streamlit + Neo4j demo; known synthetic source review only.

Run with the isolated browser-tools Python. Credentials are never printed.
Temporarily stops only this project's clean graph for the outage scenario.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.request import urlopen
from playwright.sync_api import sync_playwright,expect

ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH',str(ROOT/'data/runtime/playwright-browsers'))
OUT=ROOT/'reports/browser-demo'
TOKEN_LABEL='访问凭证（留空仅查看普通员工制度；会话需登录）'


def compose(*args):
    return subprocess.run(['docker','compose','-f','compose.clean.yml',*args],cwd=ROOT,
        capture_output=True,text=True,encoding='utf-8',check=True).stdout


def main():
    raise SystemExit('Historical midlevel verification: use scripts/verify_career_demo.py and scripts/browser_career_intake.py for current governed release. Frozen legacy evidence remains archived.')
    OUT.mkdir(parents=True,exist_ok=True)
    credentials=json.loads(compose('exec','-T','api','python','-c',
        "from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    staged=json.loads((ROOT/'reports/real-extraction-intake.json').read_text(encoding='utf-8'))
    if not staged['passed']:raise SystemExit('A verified synthetic real-extraction intake is required.')
    checks={};screenshots=[];graph_stopped=False;report={}
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':1440,'height':1100},locale='zh-CN')
        page.set_default_timeout(60000)
        def settle():
            # Streamlit sends widget changes over a persistent WebSocket; networkidle
            # alone does not wait for its rerun and expander reconciliation.
            page.wait_for_timeout(300)
            page.get_by_test_id('stStatusWidget').wait_for(state='hidden',timeout=90000)
        def shot(name):
            path=OUT/(name+'.png')
            page.screenshot(path=str(path),full_page=True,mask=[page.get_by_label(TOKEN_LABEL)])
            screenshots.append(str(path.relative_to(ROOT)))
        def login(role):
            field=page.get_by_label(TOKEN_LABEL)
            field.fill(credentials[role]);field.press('Enter')
            settle()
        def query(question,fragment):
            page.get_by_label('请输入制度问题',exact=True).fill(question)
            page.get_by_role('button',name='查询',exact=True).click()
            expect(page.get_by_text(fragment,exact=False).filter(visible=True).first).to_be_visible(timeout=90000)
        def open_section(label):
            section=page.locator('details').filter(has=page.get_by_text(label,exact=True)).first
            if section.get_attribute('open') is None:
                section.locator(':scope > summary').click()
            return section
        def choose_job():
            open_section('制度审核与发布管理')
            if page.get_by_text('原文：'+staged['matter'],exact=False).count():
                return
            selector=page.get_by_role('combobox',name='选择审核任务',exact=True)
            selector.click()
            selector.fill(staged['job_id'])
            expect(page.get_by_role('option',name=staged['job_id'],exact=True)).to_be_attached()
            selector.press('Enter')
            settle()
            open_section('制度审核与发布管理')
        try:
            page.goto('http://127.0.0.1:8518')
            page.get_by_role('button',name='查询',exact=True).wait_for()
            query('采购10万元谁审批？','单笔采购金额不超过100000元')
            checks['amount_boundary']=True;shot('01-boundary')
            query('采购超过10万元谁审批？','部门负责人、采购负责人和财务负责人依次审批')
            checks['ordered_approvals']=True
            query('采购付款缺了合同审核可以付款吗？','不得提交最终付款')
            expect(page.get_by_text('法务负责人',exact=False).filter(visible=True).first).to_be_visible()
            checks['payment_dependency']=True;shot('02-payment-dependency')
            login('employee')
            page.get_by_role('button',name='新建会话',exact=True).click()
            query('这个业务需要谁审批？','请明确业务事项')
            query('采购12万元','部门负责人、采购负责人和财务负责人依次审批')
            checks['session_clarification_resume']=True;shot('03-session')
            open_section('制度版本比较')
            page.get_by_role('button',name='比较版本',exact=True).click()
            settle()
            open_section('制度版本比较')
            expect(page.get_by_text('VER-PROC-2025',exact=False).first).to_be_visible()
            expect(page.get_by_text('VER-PROC-2026',exact=False).first).to_be_visible()
            checks['version_comparison']=True;shot('04-versions')
            query('供应商准入有哪些风险？','暂时无法取得足够制度依据')
            checks['employee_restricted_denied']=not page.get_by_text('关联关系声明',exact=False).filter(visible=True).count()
            login('compliance')
            query('供应商准入有哪些风险？','关联关系声明')
            checks['compliance_restricted_allowed']=True;shot('05-role-visibility')
            open_section('制度审核与发布管理')
            choose_job()
            expect(page.get_by_text('任务状态：pending_review',exact=True)).to_be_visible()
            reviewed=json.loads(page.get_by_label('审核条款（请核对每个字段与原文）',exact=True).input_value())
            assert reviewed['required_materials']==['联调申请表'] and reviewed['approval_roles']==['部门负责人']
            assert reviewed['applies_to']==[staged['matter']]
            checks['real_model_candidate_checked_against_known_synthetic_source']=True
            checks['compliance_publish_button_hidden']=page.get_by_role('button',name='发布已审核条款到Neo4j').count()==0
            shot('06-real-model-pending-review')
            page.get_by_role('button',name='批准此条款',exact=True).click()
            expect(page.get_by_text('审核已记录，可刷新查看。',exact=True)).to_be_visible()
            login('admin')
            choose_job()
            page.get_by_role('button',name='发布已审核条款到Neo4j',exact=True).click()
            expect(page.get_by_text('数据库已提交；问答查询会直接读取新数据。',exact=True)).to_be_visible()
            checks['reviewed_synthetic_source_published']=True;shot('07-publication')
            login('employee')
            query(staged['matter']+'需要哪些材料？','联调申请表')
            checks['real_extracted_policy_queryable']=True;shot('08-new-policy')
            compose('stop','graph');graph_stopped=True
            query('采购10万元谁审批？','暂时无法取得足够制度依据')
            expect(page.get_by_text(re.compile('query_failed.*query_failed.*query_failed.*handoff')).first).to_be_visible()
            checks['actual_database_outage_three_attempts_then_handoff']=True;shot('09-database-outage')
        except Exception as error:
            report['error_type']=type(error).__name__
            diagnostic=str(error)
            for value in credentials.values():diagnostic=diagnostic.replace(value,'[redacted]')
            (OUT/'failure-diagnostic.txt').write_text(diagnostic,encoding='utf-8')
            (OUT/'failure-text.txt').write_text(page.locator('body').inner_text(),encoding='utf-8')
            try:shot('failure')
            except Exception:pass
        finally:
            if graph_stopped:
                compose('start','graph')
                deadline=time.monotonic()+90
                recovered=False
                while time.monotonic()<deadline:
                    try:
                        with urlopen('http://127.0.0.1:8018/ready',timeout=3) as response:
                            recovered=response.status==200
                        if recovered:break
                    except Exception:pass
                    time.sleep(1)
                checks['graph_restored']=recovered
            browser.close()
    report.update(passed=bool(checks) and all(checks.values()) and 'error_type' not in report,
        checks=checks,screenshots=screenshots,environment='actual Chromium Headless Shell 141, live Streamlit over HTTP, independent real Neo4j, configured chat model',
        review='scripted browser review of a known synthetic document; not independent human review quality',
        credentials_recorded=False)
    (ROOT/'reports/browser-demo.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))
    if not report['passed']:raise SystemExit(1)


if __name__=='__main__':main()
