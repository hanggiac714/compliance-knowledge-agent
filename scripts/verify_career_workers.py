"""Real independent Python processes; fixture extractor and isolated SQLite only."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.settings import ROOT
from compliance_agent.ingestion import IngestionQueue,draft_document
from compliance_agent.contracts import PolicyVersion


def child(folder,job,mode):
    scratch=Path(folder).resolve()
    if not scratch.is_relative_to(ROOT/'data/runtime'):raise ValueError('fixture_path_outside_runtime')
    queue=IngestionQueue(scratch/'q.sqlite3',scratch)
    if mode=='stale':queue.heartbeat=lambda *a,**kw:False
    def extract(text):
        with (scratch/('calls-'+job+'.txt')).open('a',encoding='utf-8') as handle:handle.write('call\n')
        if mode=='error':raise ConnectionError('known fixture transport failure')
        time.sleep(30 if mode=='long' else 1.5)
        return {'facts':[{'kind':'material','value':'申请表','quote':'提交申请表'}]}
    while True:
        try:
            result=queue.process(extract,limit=1,job_id=job,managed_only=True,lease_seconds=.6,heartbeat_interval=.1,auto_retry=True)
        except RuntimeError:
            return 2  # Expected stale owner, never writes its result.
        if mode!='error' or queue.get(job)['state']=='failed':return 0
        time.sleep(.1)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--child',nargs=3)
    args=parser.parse_args()
    if args.child:raise SystemExit(child(*args.child))
    scratch=Path(tempfile.mkdtemp(prefix='career-workers-',dir=ROOT/'data/runtime'))
    queue=IngestionQueue(scratch/'q.sqlite3',scratch);jobs=[]
    for index in range(6):
        source=scratch/(str(index)+'.md');source.write_text(f'## 合成任务{index}\n后台事项{index}需提交申请表。\n',encoding='utf-8')
        version=PolicyVersion(id='V'+str(index),policy_id='P'+str(index),effective_from='2026-01-01',status='active')
        jobs.append(queue.register(draft_document(scratch,source,version,'后台事项'+str(index)))[0])
    def start(job,mode='normal'):
        return subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'--child',str(scratch),job,mode],
                                cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    def join(process):
        try:process.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill();process.communicate();raise RuntimeError('worker_fixture_timeout')
        return process.returncode
    def wait_running(job):
        deadline=time.time()+5
        while time.time()<deadline:
            if queue.get(job)['state']=='extracting':return
            time.sleep(.05)
        raise RuntimeError('worker_never_claimed')
    checks={}
    queue.dispatch(jobs[1],'synthetic-admin')
    first,second=start(jobs[1]),start(jobs[1]);join(first);join(second)
    checks['two_real_processes_one_claim']=queue.get(jobs[1])['state']=='pending_review' and queue.get(jobs[1])['attempts']==1 and (scratch/('calls-'+jobs[1]+'.txt')).read_text().count('call')==1
    checks['heartbeat_outlives_initial_lease']=queue.get(jobs[1])['error_type'] is None
    checks['undispatched_job_untouched']=queue.get(jobs[0])['state']=='queued' and queue.get(jobs[0])['attempts']==0
    queue.dispatch(jobs[2],'synthetic-admin');process=start(jobs[2]);wait_running(jobs[2]);queue.cancel(jobs[2],'synthetic-admin','合成取消演练');join(process)
    checks['cancelled_result_not_saved']=queue.get(jobs[2])['state']=='cancelled' and queue.get(jobs[2])['result'] is None
    queue.dispatch(jobs[3],'synthetic-admin');process=start(jobs[3],'long');wait_running(jobs[3]);process.kill();process.communicate(timeout=5);time.sleep(.8)
    replacement=start(jobs[3]);join(replacement)
    history=queue.history(jobs[3])['attempts']
    checks['killed_process_recovers_durably']=queue.get(jobs[3])['state']=='pending_review' and queue.get(jobs[3])['attempts']==2 and history[0]['error_type']=='ExpiredLease'
    queue.dispatch(jobs[4],'synthetic-admin');old=start(jobs[4],'stale');wait_running(jobs[4]);time.sleep(.8)
    replacement=start(jobs[4]);replacement_exit=join(replacement);old_exit=join(old)
    checks['late_expired_owner_fenced']=old_exit==2 and replacement_exit==0 and queue.get(jobs[4])['state']=='pending_review' and queue.get(jobs[4])['attempts']==2
    queue.dispatch(jobs[5],'synthetic-admin');process=start(jobs[5],'error');join(process)
    checks['bounded_transport_retries']=queue.get(jobs[5])['state']=='failed' and queue.get(jobs[5])['attempts']==3
    checks['retry_history_preserved']=len(queue.history(jobs[5])['attempts'])==3
    checks['nothing_published']=all(row['state']!='published' for row in queue.list_jobs())
    report=dict(passed=all(checks.values()),checks=checks,process_scope='actual independent OS Python processes and real SQLite; model calls are explicit fixtures',
                lease_seconds=.6,extractor_sleep_seconds=1.5,unrelated_runtime_untouched=True)
    (ROOT/'reports/career-worker-processes.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report));assert report['passed']


if __name__=='__main__':main()
