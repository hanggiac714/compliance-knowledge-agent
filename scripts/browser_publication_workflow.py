"""Real browser two-session release of one new known synthetic model extraction."""
import json
import os
from pathlib import Path
import uuid
from playwright.sync_api import sync_playwright, expect
from verify_clean_deployment import command, http

ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH',str(ROOT/'data/runtime/playwright-browsers'))
TOKEN_LABEL='访问凭证（留空仅查看普通员工制度；会话需登录）'


def main():
    tokens=json.loads(command('exec','-T','api','python','-c',
        "from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    _,jobs=http('/admin/jobs',token=tokens['admin'])
    if any(row['state']=='queued' for row in jobs['jobs']):
        raise SystemExit('Unrelated queued work; no fixture created.')
    suffix=uuid.uuid4().hex[:8];matter='双人治理演示'+suffix
    status,registered=http('/admin/intake',{'text':'# 合成双人发布制度\n## 审批材料\n'+matter+'须提交演示申请表，由部门负责人审批。\n',
        'policy_id':'POL-TWO-'+suffix,'version_id':'VER-TWO-'+suffix,
        'effective_from':'2026-01-01','matter':matter},tokens['admin'])
    assert status==200 and len(registered['jobs'])==1
    job=registered['jobs'][0]
    status,_=http('/admin/process?limit=1',{},tokens['admin']);assert status==200
    status,detail=http('/admin/jobs/'+job,token=tokens['compliance'])
    assert status==200 and detail['state']=='pending_review'
    candidate=detail['result']['candidate']
    assert candidate['approval_roles']==['部门负责人'] and candidate['required_materials']==['演示申请表'] and candidate['applies_to']==[matter]
    status,_=http('/admin/jobs/'+job+'/approve',{'clause':candidate},tokens['compliance']);assert status==200
    status,package=http('/governance/publication/'+job+'/package',{'as_of':'2026-11-15'},tokens['admin']);assert status==200
    identity=package['id'];checks={'real_model_synthetic_candidate_checked':True};screens=[];report={}
    out=ROOT/'reports/advanced-workflow-browser';out.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser=p.chromium.launch()
        pages=[browser.new_page(viewport={'width':1500,'height':1100},locale='zh-CN') for _ in range(2)]
        for page in pages:page.set_default_timeout(15000)
        def settle(page):
            page.wait_for_timeout(300);page.get_by_test_id('stStatusWidget').wait_for(state='hidden',timeout=60000)
        def section(page,label):
            el=page.get_by_text(label,exact=True).locator('xpath=ancestor::details[1]')
            if el.get_attribute('open') is None:el.locator(':scope > summary').click()
        def setup(page,role):
            page.goto('http://127.0.0.1:8518');field=page.get_by_label(TOKEN_LABEL);field.fill(tokens[role]);field.press('Enter');settle(page)
            section(page,'发布治理流程恢复')
            field=page.get_by_label('待恢复发布审核包ID',exact=True);field.fill(identity);field.press('Enter');settle(page)
            section(page,'发布治理流程恢复')
        def shot(page,name):
            path=out/(name+'.png')
            mask=[page.get_by_label(TOKEN_LABEL),page.get_by_label('发布恢复凭证',exact=True)]
            page.screenshot(path=str(path),full_page=True,mask=mask);screens.append(str(path.relative_to(ROOT)))
        try:
            first,second=pages
            setup(first,'admin')
            first.get_by_role('button',name='创建双人确认流程',exact=True).click();settle(first);section(first,'发布治理流程恢复')
            section(first,'核对发布快照、影响与冲突依据')
            expect(first.get_by_text(matter,exact=False).first).to_be_visible()
            first.get_by_label('发布核对理由',exact=True).fill('第一位演示管理员已核对合成原文与发布影响')
            first.get_by_role('button',name='确认此发布快照',exact=True).click()
            expect(first.get_by_text('确认已记录，请刷新查看或切换第二位确认人。',exact=True)).to_be_visible()
            checks['first_admin_confirmed_after_viewing_package']=True;shot(first,'01-first-confirmation')
            setup(second,'governance_admin_two')
            section(second,'核对发布快照、影响与冲突依据')
            expect(second.get_by_text(matter,exact=False).first).to_be_visible()
            second.get_by_label('发布核对理由',exact=True).fill('第二位独立演示身份已核对同一审核包与依据')
            second.get_by_role('button',name='确认此发布快照',exact=True).click()
            expect(second.get_by_text('确认已记录，请刷新查看或切换第二位确认人。',exact=True)).to_be_visible()
            checks['second_distinct_admin_confirmed_same_package']=True;shot(second,'02-second-confirmation')
            # Trigger a rerun without replacing the first session's recovery capability.
            first.get_by_role('button',name='创建双人确认流程',exact=True).click();settle(first);section(first,'发布治理流程恢复')
            expect(first.get_by_text('发布治理状态：ready',exact=True)).to_be_visible()
            assert len(first.get_by_label('发布恢复凭证',exact=True).input_value())>=20
            shot(first,'03-ready-with-masked-capability')
            first.get_by_role('button',name='恢复并执行已确认发布',exact=True).click()
            expect(first.get_by_text('已提交并保存发布回执。',exact=True)).to_be_visible(timeout=60000)
            checks['browser_recovered_and_published_with_capability']=True;shot(first,'04-committed')
            status,detail=http('/admin/jobs/'+job,token=tokens['admin'])
            checks['queue_matches_committed_browser_release']=status==200 and detail['state']=='published'
        except Exception as error:
            report['error_type']=type(error).__name__
            diagnostic=str(error)
            for token in tokens.values():diagnostic=diagnostic.replace(token,'[redacted]')
            for page in pages:
                for field in page.locator('input[type=password]').all():
                    value=field.input_value()
                    if value:diagnostic=diagnostic.replace(value,'[redacted]')
            (out/'failure-diagnostic.txt').write_text(diagnostic,encoding='utf-8')
            (out/'failure-type.txt').write_text(type(error).__name__,encoding='utf-8')
        finally:
            browser.close()
    report.update(passed=all(checks.values()) and len(checks)==5 and 'error_type' not in report,
        checks=checks,screenshots=screens,package_id=identity,job_id=job,
        environment='two independent Chromium sessions, real Streamlit, model extraction and Neo4j',
        review='scripted synthetic review by two local demo identities; not independent human quality evaluation')
    (ROOT/'reports/advanced-workflow-browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True));assert report['passed']


if __name__=='__main__':main()
