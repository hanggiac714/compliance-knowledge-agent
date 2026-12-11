"""Real parser + real processes/SQLite, explicit delays and killed-owner faults."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.settings import ROOT
from compliance_agent.ingestion import IngestionQueue
from compliance_agent.contracts import PolicyVersion


def child(folder,job,mode):
    root=Path(folder).resolve()
    if not root.is_relative_to(ROOT/'data/runtime'):raise ValueError('fixture_path_invalid')
    queue=IngestionQueue(root/'q.sqlite3',root);original=queue._parse_file
    def parse(snapshot):
        with (root/('parse-'+job+'.txt')).open('a') as output:output.write('parse\n')
        time.sleep(30 if mode=='long' else 1.5)
        return original(snapshot)
    queue._parse_file=parse
    if mode=='stale':queue.heartbeat=lambda *a:False
    try:queue.process(lambda text:(_ for _ in ()).throw(AssertionError('model_must_not_run')),limit=1,job_id=job,
                      managed_only=True,lease_seconds=.6,heartbeat_interval=.1)
    except RuntimeError:return 2
    return 0


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--child',nargs=3);args=parser.parse_args()
    if args.child:raise SystemExit(child(*args.child))
    root=Path(tempfile.mkdtemp(prefix='career-parser-recovery-',dir=ROOT/'data/runtime'))
    queue=IngestionQueue(root/'q.sqlite3',root)
    jobs=[]
    for index in range(4):
        version=PolicyVersion(id='V'+str(index),policy_id='P'+str(index),effective_from='2026-01-01',status='active')
        jobs.append(queue.register_file('synthetic.txt','第一项需提交申请表。\n第二项需提交申请表。'.encode(),version,'合成解析', ['employee'],'synthetic-admin')['id'])
    def start(job,mode='normal'):
        return subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'--child',str(root),job,mode],cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    def finish(process):
        process.communicate(timeout=10);return process.returncode
    def running(job):
        deadline=time.time()+5
        while time.time()<deadline:
            if queue.get(job)['state']=='extracting':return
            time.sleep(.05)
        raise RuntimeError('parser_never_started')
    checks={}
    first,second=start(jobs[0]),start(jobs[0]);finish(first);finish(second)
    item=queue.get(jobs[0]);checks['two_parser_processes_single_owner']=item['state']=='parsed' and item['attempts']==1 and (root/('parse-'+jobs[0]+'.txt')).read_text().count('parse')==1
    checks['long_parse_heartbeat']=len(item['result']['child_jobs'])==2
    process=start(jobs[1],'long');running(jobs[1]);process.kill();process.communicate(timeout=5);time.sleep(.8)
    finish(start(jobs[1]));item=queue.get(jobs[1]);ids=item['result']['child_jobs']
    checks['parse_restart_creates_single_child_set']=item['state']=='parsed' and item['attempts']==2 and len(ids)==len(set(ids))==2
    again=IngestionQueue(queue.path,root)
    checks['persisted_receipt_after_new_process']=again.replay(jobs[1])['child_jobs']==ids
    process=start(jobs[2]);running(jobs[2]);queue.cancel(jobs[2],'synthetic-admin','解析过程取消演练');finish(process)
    checks['cancelled_parser_no_child_registration']=queue.get(jobs[2])['state']=='cancelled' and not any(row['parent_id']==jobs[2] for row in queue.list_jobs())
    old=start(jobs[3],'stale');running(jobs[3]);time.sleep(.8);replacement=start(jobs[3]);old_exit=finish(old);new_exit=finish(replacement)
    item=queue.get(jobs[3]);checks['late_parser_cannot_duplicate_children']=old_exit==2 and new_exit==0 and item['attempts']==2 and len(item['result']['child_jobs'])==2
    checks['nothing_approved_or_published']=all(row['state'] not in {'approved','published'} for row in queue.list_jobs())
    report=dict(passed=all(checks.values()),checks=checks,scope='actual parser, independent Python processes and SQLite; injected delay/lost heartbeat/kill; no model or graph publication')
    (ROOT/'reports/career-parse-recovery.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report));assert report['passed']


if __name__=='__main__':main()
