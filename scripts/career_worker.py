"""Persistent model worker; consumes only explicitly dispatched jobs by default."""
import argparse
from pathlib import Path
import signal
import sys
from threading import Event
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.admin_api import queue
from compliance_agent.model_extraction import extract_with_model
from compliance_agent.model_client import configured


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--once',action='store_true')
    parser.add_argument('--job')
    parser.add_argument('--lease-seconds',type=float,default=60)
    parser.add_argument('--heartbeat-seconds',type=float,default=5)
    parser.add_argument('--poll-seconds',type=float,default=.5)
    args=parser.parse_args()
    if not .1<=args.poll_seconds<=10:raise ValueError('poll_interval_out_of_range')
    stop=Event()
    for name in ['SIGTERM','SIGINT']:
        if hasattr(signal,name):signal.signal(getattr(signal,name),lambda *_:stop.set())
    tasks=queue()
    while not stop.is_set():
        try:
            kinds=None if configured() else ['file_parse']
            result=tasks.process(extract_with_model,limit=1,job_id=args.job,
                lease_seconds=args.lease_seconds,heartbeat_interval=args.heartbeat_seconds,
                managed_only=args.job is None,auto_retry=True,task_kinds=kinds)
            if result:print('worker_result',result[0]['id'],result[0]['state'],flush=True)
        except RuntimeError as error:
            # Safe lease errors only; source/model exception messages are not logged.
            print('worker_state_conflict',type(error).__name__,flush=True);result=[]
        if args.once:return
        if not result:stop.wait(args.poll_seconds)


if __name__=='__main__':main()
