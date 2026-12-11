"""Real Chromium governance UI; scripted decision on a known synthetic case."""
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from verify_clean_deployment import command, http

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH', str(ROOT/'data/runtime/playwright-browsers'))
TOKEN_LABEL = '访问凭证（留空仅查看普通员工制度；会话需登录）'


def main():
    staged = json.loads((ROOT/'reports/advanced-governance-live.json').read_text(encoding='utf-8'))
    assert staged['passed']
    tokens = json.loads(command('exec', '-T', 'api', 'python', '-c',
        "from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    output = ROOT/'reports/advanced-governance-browser'
    output.mkdir(exist_ok=True)
    checks, screenshots, result = {}, [], {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1500, 'height': 1100}, locale='zh-CN')
        page.set_default_timeout(15000)

        def settle():
            page.wait_for_timeout(300)
            page.get_by_test_id('stStatusWidget').wait_for(state='hidden', timeout=60000)

        def section(label):
            box = page.locator('details').filter(has=page.get_by_text(label, exact=True)).first
            if box.get_attribute('open') is None:
                box.locator(':scope > summary').click()
            return box

        def login(role):
            field = page.get_by_label(TOKEN_LABEL)
            field.fill(tokens[role]); field.press('Enter'); settle()

        def shot(name):
            path = output/(name+'.png')
            page.screenshot(path=str(path), full_page=True, mask=[page.get_by_label(TOKEN_LABEL)])
            screenshots.append(str(path.relative_to(ROOT)))

        try:
            page.goto('http://127.0.0.1:8518')
            login('employee')
            checks['employee_governance_controls_hidden'] = page.get_by_text('制度变更影响分析', exact=True).count() == 0
            login('compliance')
            section('制度变更影响分析')
            page.get_by_label('加载可见条款', exact=True).press('Space')
            settle(); section('制度变更影响分析')
            selector = page.get_by_role('combobox', name='拟变更条款', exact=True)
            selector.click(); selector.fill('CLAUSE-CONTRACT-001'); selector.press('Enter')
            settle(); section('制度变更影响分析')
            page.get_by_role('button', name='分析下游影响', exact=True).click()
            expect(page.get_by_text('分析状态：complete', exact=True)).to_be_visible(timeout=60000)
            expect(page.get_by_text('CLAUSE-PAYMENT-001', exact=False).first).to_be_visible()
            checks['real_ui_contract_payment_impact'] = True
            shot('01-dependency-impact')
            section('制度冲突候选与人工裁决')
            expect(page.get_by_text(staged['matter'], exact=False).first).to_be_visible()
            expect(page.get_by_text('治理状态：pending_review', exact=True)).to_be_visible()
            checks['real_ui_paired_candidate_pending'] = True
            shot('02-paired-review')
            selector = page.get_by_role('combobox', name='人工裁决结论', exact=True)
            selector.click(); selector.fill('需要修订或补充条件'); selector.press('Enter')
            settle(); section('制度冲突候选与人工裁决')
            page.get_by_label('裁决理由（至少5个字符）', exact=True).fill(
                '合成差异仅用于演示，需由制度负责人明确两项审批是否应同时履行。')
            page.get_by_role('button', name='记录人工裁决', exact=True).click()
            expect(page.get_by_text('人工裁决已记录，未自动修改制度或发布。', exact=True)).to_be_visible()
            checks['real_ui_scripted_synthetic_decision_saved'] = True
            shot('03-review-decision')
            status, detail = http('/governance/conflicts/'+staged['case_id']+'?as_of=2026-11-15', token=tokens['compliance'])
            checks['http_state_and_authenticated_actor_match_ui'] = status == 200 and detail['state'] == 'needs_revision' and detail['revision'] == 1 and detail['events'][0]['actor'] == 'clean-compliance'
        except Exception as error:
            result['error_type'] = type(error).__name__
            message = str(error)
            for token in tokens.values():
                message = message.replace(token, '[redacted]')
            (output/'failure-diagnostic.txt').write_text(message, encoding='utf-8')
            (output/'failure-text.txt').write_text(page.locator('body').inner_text(), encoding='utf-8')
            shot('failure')
        finally:
            browser.close()
    result.update(passed=bool(checks) and all(checks.values()) and 'error_type' not in result,
                  checks=checks, screenshots=screenshots,
                  environment='actual Chromium, live Streamlit/HTTP API, real independent Neo4j',
                  review='scripted decision on known synthetic facts, not independent human quality evaluation')
    (ROOT/'reports/advanced-governance-browser.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=True))
    assert result['passed']


if __name__ == '__main__':
    main()
