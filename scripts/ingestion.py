"""Operator CLI: register, extract, inspect, review and publish policies."""
import argparse
import json
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT / 'src'))
from compliance_agent.ingestion import IngestionQueue, draft_document
from compliance_agent.contracts import PolicyDataset, Clause, PolicyVersion
from compliance_agent.model_extraction import extract_with_model
from compliance_agent.neo4j_importer import import_dataset
from compliance_agent.settings import load_project_env, neo4j_driver, neo4j_database


def main():
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('draft');p.add_argument('source',type=Path);p.add_argument('--policy',required=True);p.add_argument('--version',required=True);p.add_argument('--effective-from',required=True);p.add_argument('--matter',required=True);p.add_argument('--output',type=Path,required=True)
    p=sub.add_parser('register');p.add_argument('dataset',type=Path)
    p=sub.add_parser('process');p.add_argument('--limit',type=int,default=20);p.add_argument('--retry-failed',action='store_true')
    sub.add_parser('list')
    for command in ['show','replay','publish']:
        p=sub.add_parser(command);p.add_argument('job')
    p=sub.add_parser('approve');p.add_argument('job');p.add_argument('reviewed_clause',type=Path);p.add_argument('--reviewer',required=True);p.add_argument('--reason',default='')
    p=sub.add_parser('reject');p.add_argument('job');p.add_argument('--reviewer',required=True)
    p=sub.add_parser('retry');p.add_argument('job');p.add_argument('--reviewer',required=True)
    args=parser.parse_args()
    if args.command=='publish':
        parser.error('Direct CLI publication disabled. Use the authenticated governance package, two confirmations and resume endpoints.')
    queue=IngestionQueue(ROOT/'data/runtime/ingestion.sqlite3',ROOT)
    if args.command=='draft':
        version=PolicyVersion(id=args.version,policy_id=args.policy,effective_from=args.effective_from,status='active')
        dataset=draft_document(ROOT,args.source,version,args.matter)
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(dataset.model_dump_json(indent=2),encoding='utf-8')
        result={'draft':str(args.output),'clauses':len(dataset.clauses),'status':'requires_extraction_and_review'}
    elif args.command=='register':
        data=PolicyDataset.model_validate_json(args.dataset.read_text(encoding='utf-8-sig'))
        result={'jobs':queue.register(data)}
    elif args.command=='process':
        load_project_env()
        result=queue.process(extract_with_model,args.limit,args.retry_failed)
    elif args.command=='list':result=queue.list_jobs()
    elif args.command=='show':result=queue.get(args.job)
    elif args.command=='replay':result=queue.replay(args.job)
    elif args.command=='approve':
        clause=Clause.model_validate_json(args.reviewed_clause.read_text(encoding='utf-8-sig'))
        result=queue.approve(args.job,clause,args.reviewer,args.reason)
    elif args.command=='reject':
        queue.reject(args.job,args.reviewer);result={'state':'rejected'}
    elif args.command=='retry':
        queue.retry(args.job,args.reviewer);result={'state':'queued'}
    else:
        driver=neo4j_driver()
        try:result=queue.publish(args.job,lambda dataset:import_dataset(driver,dataset,ROOT,neo4j_database()))
        finally:driver.close()
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
