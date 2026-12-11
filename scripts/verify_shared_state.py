"""Actual PostgreSQL, two API processes and independent worker recovery.

Only explicit synthetic tasks are touched. Delays/CAS writes are protocol fixtures;
one HTTP question uses the project's configured real model and Neo4j.
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.settings import ROOT
from compliance_agent.admin_api import queue
from compliance_agent.api import session_store
from compliance_agent.access import principal_from_token
from compliance_agent.relational import connect
import httpx


def child(mode,identity):
    if mode=='session':
        tokens=json.loads((ROOT/'data/runtime/access-tokens.local.json').read_text())
        principal=principal_from_token(tokens['employee'])
        store=session_store()
        try:store.save(identity,principal,'2026-11-21',1,None,'known CAS fixture','storage_protocol_fixture','fixture')
        except ValueError:return 2
        return 0
    tasks=queue();original=tasks._parse_file
    def delayed(snapshot):
        time.sleep(30 if mode=='slow' else 1)
        return original(snapshot)
    tasks._parse_file=delayed
    try:tasks.process(None,limit=1,job_id=identity,lease_seconds=.8,heartbeat_interval=.15,task_kinds=['file_parse'])
    except RuntimeError:return 2
    return 0


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--child',nargs=2);args=parser.parse_args()
    if args.child:raise SystemExit(child(*args.child))
    tokens=json.loads((ROOT/'data/runtime/access-tokens.local.json').read_text())
    identity=uuid.uuid4().hex[:10];checks={};processes=[]
    def start(mode,job):
        process=subprocess.Popen([sys.executable,__file__,'--child',mode,job],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        processes.append(process);return process
    def finish(process):
        process.communicate(timeout=15);return process.returncode
    def call(port,path,payload=None,role='admin'):
        with httpx.Client(timeout=90) as client:
            response=client.request('GET' if payload is None else 'POST','http://127.0.0.1:'+str(port)+path,
                json=payload,headers={'X-Compliance-Token':tokens[role]})
            return response.status_code,response.json()
    servers=[]
    try:
        for port in [8021,8022]:
            process=subprocess.Popen([sys.executable,'-m','uvicorn','compliance_agent.api:app','--host','127.0.0.1','--port',str(port),'--no-access-log'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            servers.append(process)
        for port in [8021,8022]:
            deadline=time.time()+30
            while time.time()<deadline:
                try:
                    if call(port,'/ready')[0]==200:break
                except httpx.HTTPError:pass
                time.sleep(.2)
            else:raise RuntimeError('api_dependency_not_ready')
        checks['two_api_processes_ready']=len({s.pid for s in servers})==2
        payload=dict(filename='shared-synthetic.txt',content_base64=base64.b64encode('共享后台演示需提交申请表。'.encode()).decode(),
            policy_id='POL-PG-'+identity,version_id='VER-PG-'+identity,effective_from='2026-01-01',matter='共享后台演示'+identity,extract_after_parse=False)
        with ThreadPoolExecutor(2) as pool:
            created=list(pool.map(lambda port:call(port,'/admin/intake/file/queue',payload),[8021,8022]))
        assert all(status==200 for status,_ in created)
        job=created[0][1]['job_id']
        checks['concurrent_api_registration_single_task']=job==created[1][1]['job_id']
        tasks=queue()
        checks['one_registration_event']=len(tasks.history(job)['events'])==1
        # Two independent workers use real parser and short lease+heartbeat.
        first,second=start('normal',job),start('normal',job)
        checks['two_worker_processes_single_owner']=finish(first)==0 and finish(second)==0 and tasks.get(job)['attempts']==1
        checks['peer_api_sees_durable_children']=call(8022,'/admin/jobs/'+job)[1]['state']=='parsed' and len(tasks.get(job)['result']['child_jobs'])==1
        # Actually terminate an owner after claim and recover its expired lease.
        _,new=call(8021,'/admin/intake/file/queue',payload|dict(version_id='VER-PG-RESTART-'+identity))
        recovery=new['job_id'];slow=start('slow',recovery)
        deadline=time.time()+5
        while time.time()<deadline and tasks.get(recovery)['state']!='extracting':time.sleep(.05)
        assert tasks.get(recovery)['state']=='extracting'
        slow.kill();slow.communicate(timeout=5);time.sleep(1)
        restart=start('normal',recovery)
        checks['killed_pg_worker_recovered']=finish(restart)==0 and tasks.get(recovery)['state']=='parsed' and tasks.get(recovery)['attempts']==2
        sid='pg-shared-'+identity
        status,answer=call(8021,'/ask',dict(question='采购需要什么材料？',session_id=sid,as_of='2026-11-21'),role='employee')
        assert status==200
        history_code,history=call(8022,'/sessions/'+sid,role='employee')
        checks['real_model_session_visible_on_peer']=history_code==200 and len(history['turns'])==1
        checks['peer_rejects_different_identity']=call(8022,'/sessions/'+sid,role='compliance')[0]==403
        one,two=start('session',sid),start('session',sid)
        codes=sorted([finish(one),finish(two)])
        checks['optimistic_session_race_single_revision']=codes==[0,2] and len(call(8022,'/sessions/'+sid,role='employee')[1]['turns'])==2
        # Existing publication receipts/packages/events imported, compared by migration.
        with connect(None,'postgres') as conn:
            counts={name:conn.execute('SELECT count(*) FROM '+name).fetchone()[0] for name in ['publication_packages','publication_workflows','publication_workflow_events']}
        checks['historical_governance_preserved']=all(counts.values())
        report=dict(passed=all(checks.values()),checks=checks,parent_id=job,recovered_parent_id=recovery,session_id=sid,
            api_processes=2,worker_processes=4,governance_counts=counts,
            scope='real PostgreSQL, actual two API processes, actual parser process race/kill/recovery; one configured model+Neo4j session; CAS append is explicit fixture')
        (ROOT/'reports/career-shared-state.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report));assert report['passed']
    finally:
        for process in processes+servers:
            if process.poll() is None:process.terminate()
        for process in processes+servers:
            if process.poll() is None:
                try:process.wait(timeout=5)
                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)


if __name__=='__main__':main()
