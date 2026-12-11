"""Real HTTP and Neo4j admin verification; fixture extraction is NOT model evidence."""
import json,os,sys,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
os.environ['COMPLIANCE_GRAPH_BACKEND']='neo4j'
os.environ['COMPLIANCE_INGESTION_DB']=str(ROOT/'data/runtime'/('admin-verification-'+uuid.uuid4().hex+'.sqlite3'))
from fastapi.testclient import TestClient
from compliance_agent.api import app
from compliance_agent.admin_api import queue


def main():
    raise SystemExit('Historical midlevel verification: use scripts/verify_career_demo.py and scripts/browser_career_intake.py for current governed release. Frozen legacy evidence remains archived.')
    credentials=json.loads((ROOT/'.access-tokens.local.json').read_text(encoding='utf-8'))
    def headers(role):return {'X-Compliance-Token':credentials[role]}
    client=TestClient(app)
    assert client.get('/admin/jobs',headers=headers('employee')).status_code==403
    request={'text':'# 管理验收合成制度\n\n仅用于本项目功能验收。\n\n## 申请材料\n\n管理验收申请需提交管理验收申请表。\n',
             'policy_id':'POL-ADMIN-VERIFICATION','version_id':'VER-ADMIN-VERIFICATION-2026',
             'effective_from':'2026-01-01','matter':'管理验收申请'}
    response=client.post('/admin/intake',headers=headers('admin'),json=request)
    assert response.status_code==200,response.text
    job=response.json()['jobs'][0]
    assert client.post('/admin/jobs/'+job+'/publish',headers=headers('admin')).status_code==409
    q=queue()
    q.process(lambda text:{'facts':[{'kind':'material','value':'管理验收申请表','quote':'提交管理验收申请表'}]},limit=1)
    detail=client.get('/admin/jobs/'+job,headers=headers('compliance')).json()
    reviewed=client.post('/admin/jobs/'+job+'/approve',headers=headers('compliance'),json={'clause':detail['result']['candidate']})
    assert reviewed.status_code==200,reviewed.text
    published=client.post('/admin/jobs/'+job+'/publish',headers=headers('admin'))
    assert published.status_code==200,published.text
    result=client.post('/ask',headers=headers('employee'),json={'question':'管理验收申请需要哪些材料'})
    assert result.status_code==200,result.text
    assert result.json()['status']=='answered',result.text
    assert '管理验收申请表' in result.json()['answer']
    report={'backend':'real-neo4j','transport':'HTTP-testclient','extraction':'fixture_not_model',
            'reviewer':'scripted_authenticated_review_not_human_quality_evaluation',
            'checks':{'employee_cannot_list_jobs':True,'unapproved_publish_blocked':True,
                      'reviewer_from_server_identity':True,'approved_published':True,'new_policy_queryable_without_cache_reset':True},
            'query_clause_ids':[e['clause_id'] for e in result.json()['evidence']]}
    (ROOT/'reports/admin-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('REAL_ADMIN_OK intake_review_publish_query=passed extraction=fixture')


if __name__=='__main__':main()
