import hashlib
import json
import pytest
from fastapi.testclient import TestClient
from compliance_agent.api import app
from compliance_agent import admin_api


@pytest.fixture
def setup_admin(monkeypatch,tmp_path):
    identities={hashlib.sha256(role.encode()).hexdigest():{'subject':'test-'+role,'role':role} for role in ['employee','compliance','admin']}
    monkeypatch.setenv('COMPLIANCE_IDENTITIES_JSON',json.dumps(identities))
    monkeypatch.setenv('COMPLIANCE_INGESTION_DB',str(tmp_path/'queue.sqlite3'))
    monkeypatch.setattr(admin_api,'ROOT',tmp_path)
    return TestClient(app)


def headers(role):return {'X-Compliance-Token':role}


def test_admin_access_and_intake_validation(setup_admin):
    client=setup_admin
    assert client.get('/admin/jobs').status_code==401
    assert client.get('/admin/jobs',headers=headers('employee')).status_code==403
    assert client.get('/admin/jobs',headers=headers('compliance')).status_code==200
    body={'text':'# 新制度\n## 审批\n新申请由财务审批。\n','policy_id':'P-TEST','version_id':'V-TEST','effective_from':'2026-01-01','matter':'新申请'}
    assert client.post('/admin/intake',json=body,headers=headers('compliance')).status_code==403
    assert client.post('/admin/intake',json=body|{'effective_from':'bad'},headers=headers('admin')).status_code==422
    result=client.post('/admin/intake',json=body,headers=headers('admin'))
    assert result.status_code==200,result.text
    job=result.json()['jobs'][0]
    assert client.get('/admin/jobs/'+job,headers=headers('employee')).status_code==403
    assert client.get('/admin/jobs/'+job,headers=headers('compliance')).json()['state']=='queued'
    assert client.post('/admin/jobs/'+job+'/publish',headers=headers('compliance')).status_code==403


def test_review_publish_gate_and_server_reviewer(setup_admin,monkeypatch):
    client=setup_admin
    body={'text':'# 新制度\n## 审批\n新申请由财务审批。\n','policy_id':'P-TEST','version_id':'V-TEST','effective_from':'2026-01-01','matter':'新申请'}
    job=client.post('/admin/intake',json=body,headers=headers('admin')).json()['jobs'][0]
    q=admin_api.queue()
    q.process(lambda text:{'facts':[{'kind':'role','value':'财务','quote':'财务审批'}]},limit=1)
    candidate=q.get(job)['result']['candidate']
    result=client.post('/admin/jobs/'+job+'/approve',json={'clause':candidate},headers=headers('compliance'))
    assert result.status_code==200,result.text
    assert result.json()['reviewer']=='test-compliance'
    assert client.post('/admin/jobs/'+job+'/approve',json={'clause':candidate},headers=headers('compliance')).status_code==409
    assert client.get('/admin/jobs/'+job,headers=headers('compliance')).json()['state']=='approved'


def test_missing_model_configuration_does_not_consume_jobs(setup_admin,monkeypatch):
    monkeypatch.setattr(admin_api,'load_project_env',lambda:None)
    for name in ['COMPLIANCE_LLM_BASE_URL','COMPLIANCE_LLM_API_KEY','COMPLIANCE_LLM_MODEL']:
        monkeypatch.delenv(name,raising=False)
    response=setup_admin.post('/admin/process',headers=headers('admin'))
    assert response.status_code==409
    assert response.json()['detail']=='project_model_configuration_required'
    assert setup_admin.post('/admin/process?limit=20',headers=headers('admin')).status_code==422


def test_history_and_replay_keep_rejected_attempts_and_require_reviewer(setup_admin):
    client=setup_admin
    body={'text':'# 新制度\n## 审批\n新申请由财务审批。\n','policy_id':'P-HISTORY','version_id':'V-HISTORY','effective_from':'2026-01-01','matter':'新申请'}
    job=client.post('/admin/intake',json=body,headers=headers('admin')).json()['jobs'][0]
    q=admin_api.queue()
    q.process(lambda text:{'facts':[{'kind':'role','value':'总经理','quote':'总经理审批'}]},limit=1)
    assert q.get(job)['state']=='rejected'
    assert client.post('/admin/jobs/'+job+'/retry',headers=headers('compliance')).status_code==200
    q.process(lambda text:{'facts':[{'kind':'role','value':'财务','quote':'财务审批'}]},limit=1)
    history=client.get('/admin/jobs/'+job+'/history',headers=headers('compliance')).json()
    assert [a['state'] for a in history['attempts']]==['rejected','pending_review']
    assert 'retry_requested' in [e['event'] for e in history['events']]
    replay='/admin/jobs/'+job+'/replay'
    assert client.get(replay+'?attempt=1',headers=headers('compliance')).json()['status']=='rejected'
    assert client.get(replay+'?attempt=2',headers=headers('compliance')).json()['status']=='pending_review'
    assert q.get(job)['state']=='pending_review' and q.get(job)['attempts']==2
    for endpoint in ['/admin/jobs/'+job+'/history',replay]:
        assert client.get(endpoint).status_code==401
        assert client.get(endpoint,headers=headers('employee')).status_code==403
    assert client.get(replay+'?attempt=0',headers=headers('admin')).status_code==422
    assert client.get(replay+'?attempt=9',headers=headers('admin')).status_code==404


def test_transport_failure_has_metadata_but_no_replay_result(setup_admin):
    client=setup_admin
    body={'text':'# 新制度\n## 审批\n新申请由财务审批。\n','policy_id':'P-FAIL','version_id':'V-FAIL','effective_from':'2026-01-01','matter':'新申请'}
    job=client.post('/admin/intake',json=body,headers=headers('admin')).json()['jobs'][0]
    def unavailable(text):raise ConnectionError('sensitive-provider-body')
    admin_api.queue().process(unavailable,limit=1)
    response=client.get('/admin/jobs/'+job+'/history',headers=headers('compliance'))
    assert response.json()['attempts']==[{'attempt':1,'state':'failed','error_type':'ConnectionError'}]
    assert 'sensitive-provider-body' not in response.text
    assert client.get('/admin/jobs/'+job+'/replay?attempt=1',headers=headers('compliance')).status_code==409
    assert client.get('/admin/jobs/unknown/history',headers=headers('compliance')).status_code==404
