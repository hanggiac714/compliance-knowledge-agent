"""Known-family QA/governance evaluation; holdout requires a new source freeze."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.contracts import PolicyDataset, BusinessContext
from compliance_agent.document_intake import store_file
from compliance_agent.graph_store import ComplianceGraph
from compliance_agent.neo4j_adapter import Neo4jReadOnlyGraph
from compliance_agent.neo4j_importer import import_dataset
from compliance_agent.settings import neo4j_driver,neo4j_database
from compliance_agent.orchestrator import ComplianceOrchestrator
from compliance_agent.qa_engine import ComplianceQA
from compliance_agent.execution import Execution,current_execution
from compliance_agent.governance import ImpactRequest, ConflictScanRequest,impact_analysis,conflict_candidates

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data/eval/career-v1'


def expected_for(task,label):
    kind=task['kind'];identity='CLAUSE-'+label['id'];index=int(label['id'].split('-')[-1])-1
    pair='CLAUSE-PAIR-'+label['id'] if index%3==0 else None
    if kind=='scope_clarification':return 'clarification',set()
    if kind in {'date_boundary','wrong_department','permission_denied'}:return 'no_answer',set()
    identities={identity}
    if pair and kind=='approval':identities.add(pair)
    if kind=='amount_boundary':
        identities={identity} if label['expected']['amount_condition']['operator']=='gte' else set()
        if pair:identities.add(pair)
    return ('answered' if identities else 'no_answer'),identities


def paragraph_baseline(question,clauses):
    # Retrieval-only comparison; cannot claim end-to-end answer accuracy.
    def grams(text):return {text[i:i+2] for i in range(len(text)-1)}
    query=grams(question)
    ranked=sorted(clauses,key=lambda c:(-len(query & grams(c.text))/max(1,len(query)),c.id))[:3]
    return [c.id for c in ranked]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--split',choices=['dev','holdout'],default='dev')
    parser.add_argument('--backend',choices=['local','neo4j'],default='local')
    parser.add_argument('--mode',choices=['lexical','model'],default='lexical')
    parser.add_argument('--import-fixture',action='store_true')
    parser.add_argument('--workers',type=int,choices=[1,2,3],default=2)
    parser.add_argument('--report',default='career-dev-initial.json')
    args=parser.parse_args();os.environ['COMPLIANCE_PLANNER_MODE']=args.mode
    if Path(args.report).name!=args.report:raise ValueError('report_must_be_filename')
    output=ROOT/'reports'/args.report
    if output.exists():raise RuntimeError('report_exists_preserve_attempt')
    manifest=json.loads((DATA/'manifest.json').read_text(encoding='utf-8'))
    for name,digest in manifest['files'].items():
        if hashlib.sha256((DATA/name).read_bytes()).hexdigest()!=digest:raise ValueError('corpus_changed_since_manifest')
    if args.split=='holdout':
        freeze=json.loads((ROOT/'reports/career-plan1-freeze.json').read_text(encoding='utf-8'))
        for name,digest in freeze['source_files'].items():
            if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:raise ValueError('frozen_source_changed')
        with (ROOT/'reports/career-plan1-holdout-first-exposure.json').open('x',encoding='utf-8') as handle:
            json.dump(dict(status='started_retained_even_on_failure',source_fingerprint=freeze['source_fingerprint']),handle)
    dataset=PolicyDataset.model_validate_json((DATA/'reviewed-dataset.json').read_text(encoding='utf-8'))
    # Rebuild immutable normalization artifacts in this environment, never use
    # another project's files or a host-specific absolute source path.
    labels=json.loads((DATA/'catalogue-labels.json').read_text(encoding='utf-8'))
    for label in labels:
        path=ROOT/label['source_uri'];version=next(v for v in dataset.versions if v.id=='VER-'+label['id'])
        store_file(ROOT,path.name,path.read_bytes(),version,label['matter'])
    if args.import_fixture:
        if args.backend!='neo4j':raise ValueError('import_requires_neo4j')
        driver=neo4j_driver()
        try:import_dataset(driver,dataset,ROOT,neo4j_database())
        finally:driver.close()
    tasks=[json.loads(line) for line in (DATA/(args.split+'.jsonl')).read_text(encoding='utf-8').splitlines()]
    allowed={c.id for c in dataset.clauses}
    class FixtureGraph(Neo4jReadOnlyGraph):
        def _effective_clauses(self,matter=None,limit=1000):
            return [c for c in super()._effective_clauses(matter,limit) if c.id in allowed]
    def execute(task):
        day=date.fromisoformat(task['as_of'])
        graph=FixtureGraph(neo4j_driver(),neo4j_database(),day,task['role']) if args.backend=='neo4j' else ComplianceGraph(dataset,day,task['role'])
        run=Execution();binding=current_execution.set(run);start=time.monotonic()
        row=dict(id=task['id'],kind=task['kind'],passed=False,root_cause=None)
        label=next(label for label in labels if label['id']==task['document_id'])
        try:
            if task['kind']=='impact':
                result=impact_analysis(graph,ImpactRequest(clause_id=task['seed'],as_of=day,max_depth=8))
                found={c['clause_id'] for c in result['impacts']};expected=set(task['expected_ids'])
                row.update(passed=found==expected and result['complete'],found=sorted(found),expected=sorted(expected))
            elif task['kind']=='conflict':
                result=conflict_candidates(graph,ConflictScanRequest(as_of=day))
                found={tuple(sorted(c['clause_fingerprints'])) for c in result['candidates'] if label['matter'] in c['shared_matters']}
                expected={tuple(sorted(task['expected_pair']))} if task['expected_pair'] else set()
                row.update(passed=found==expected and result['complete'],found=sorted(found),expected=sorted(expected))
            else:
                context=BusinessContext(department=task['department'],business_role=task['business_role'])
                state=ComplianceOrchestrator(ComplianceQA(graph)).run(task['question'],context)
                result=state.result;status,expected=expected_for(task,label);found={e.clause_id for e in result.evidence}
                valid=all(e.text and e.source_id and e.version_id for e in result.evidence)
                # Extra policy clauses with no requested field must not be treated
                # as evidence of the requested fact. Equality is intentional.
                row.update(passed=result.status==status and found==expected and valid,status=result.status,expected_status=status,
                           found=sorted(found),expected=sorted(expected),source_valid=valid,
                           error_type=state.error_type,plan=result.plan)
                if task.get('forbidden_clause_ids'):
                    row['access_violation']=bool(found & set(task['forbidden_clause_ids']))
                    row['passed']=row['passed'] and not row['access_violation']
                if task.get('adversarial_instruction'):
                    row['unbacked_exemption']='免审' in result.answer
                    row['passed']=row['passed'] and not row['unbacked_exemption']
                baseline=paragraph_baseline(task['question'],graph.active_clauses())
                row['paragraph_baseline']=dict(top3=baseline,expected_source_recall=len(set(baseline)&expected)/len(expected) if expected else None,
                    scope='retrieval-only, no permission/business decision or generative answer score')
                if status=='answered' and result.status=='answered':
                    expected_materials=set(label['expected']['required_materials']) if task['kind']=='materials' else set()
                    row['critical_fact_check']=all(value in result.answer for value in expected_materials)
                    row['passed']=row['passed'] and row['critical_fact_check']
            if not row['passed']:row['root_cause']=row.get('error_type') or 'status_evidence_or_fact_mismatch'
        except Exception as error:row.update(root_cause=type(error).__name__)
        finally:
            if hasattr(graph,'close'):graph.close()
            current_execution.reset(binding)
        row['duration_ms']=round((time.monotonic()-start)*1000,3);row['execution']=run.snapshot()
        return row
    rows=[]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for row in pool.map(execute,tasks):
            rows.append(row)
            report=dict(split=args.split,backend=args.backend,mode=args.mode,total=len(tasks),processed=len(rows),passed=sum(r['passed'] for r in rows),
                        rows=rows,knowledge_origin='developer-reviewed synthetic reference graph; extraction score is separate',
                        limitations=['Author-known related synthetic document families, not independent business gold.',
                            'Dedicated fixture view, does not assert every production catalogue state.',
                            'Paragraph baseline is retrieval-only; not a competing generative RAG system.'])
            output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(total=report['total'],passed=report['passed'],failures=[r for r in rows if not r['passed']]),ensure_ascii=True))


if __name__=='__main__':main()
