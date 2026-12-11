"""Recoverable projection worker; never runs extraction or approvals."""
import argparse
from pathlib import Path
import signal
import sys
from threading import Event
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.knowledge_store import runtime_store
from compliance_agent.knowledge_projection import process_projection
from compliance_agent.settings import neo4j_driver,neo4j_database

parser=argparse.ArgumentParser();parser.add_argument('--once',action='store_true');args=parser.parse_args()
stop=Event()
for name in ['SIGTERM','SIGINT']:
    if hasattr(signal,name):signal.signal(getattr(signal,name),lambda *_:stop.set())
driver=neo4j_driver()
try:
    while not stop.is_set():
        result=process_projection(runtime_store(),driver,neo4j_database())
        print('projection_result',result['state'],result.get('revision'),flush=True)
        if args.once:break
        stop.wait(2 if result['state']=='failed' else .5)
finally:driver.close()
