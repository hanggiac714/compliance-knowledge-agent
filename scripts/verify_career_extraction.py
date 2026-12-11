"""Container-side real model field assessment over 20 author-known documents."""
import json
from datetime import datetime,timezone
from pathlib import Path
from compliance_agent.settings import ROOT
from compliance_agent.document_intake import parse_file,normalized_block
from compliance_agent.model_extraction import extract_with_model
from compliance_agent.execution import Execution,current_execution


def main():
    labels=json.loads((ROOT/'data/eval/career-v1/extraction-labels.json').read_text(encoding='utf-8'))
    destination=ROOT/'reports/career-extraction-quality.json'
    if destination.exists():raise RuntimeError('report_exists_preserve_prior_attempt')
    rows=[]
    for label in labels:
        run=Execution();binding=current_execution.set(run)
        try:
            path=ROOT/label['source_uri']
            blocks,warnings=parse_file(path.name,path.read_bytes())
            text='\n'.join(normalized_block(b) for b in blocks)
            result=extract_with_model(text)
            fields=result['payload'].get('fields') or {}
            facts=result['payload'].get('facts',[])
            actual=dict(approval_roles=[s['role'] for s in fields.get('approval_steps',[])],
                        required_materials=[f['value'] for f in facts if f['kind']=='material'],
                        amount_condition={k:v for k,v in (fields.get('amount_condition') or {}).items() if k!='quote'},
                        applicable_departments=[r['value'] for r in fields.get('applicable_departments',[])],
                        applicable_business_roles=[r['value'] for r in fields.get('applicable_business_roles',[])],
                        effective_from=(fields.get('effective_from') or {}).get('value'),
                        exceptions=[r['value'] for r in fields.get('exceptions',[])],
                        dependencies=[r['value'] for r in fields.get('dependencies',[])])
            if actual['amount_condition']:
                actual['amount_condition']['value']=str(actual['amount_condition']['value'])
                actual['amount_condition'].setdefault('currency','CNY')
            # Ignore boundary sentence punctuation, never remove qualifiers or
            # reorder approval roles. Preserve original values in the report.
            canonical=lambda values:{''.join(value.split()).rstrip('。；.') for value in values}
            matched={key:actual[key]==value if key in {'approval_roles','amount_condition','effective_from'} else canonical(actual[key])==canonical(value)
                     for key,value in label['expected'].items()}
            rows.append(dict(id=label['id'],completed=True,quote_check=result['status'],errors=result['errors'],
                             actual=actual,expected=label['expected'],matched=matched,
                             payload=result['payload'],execution=run.snapshot(),warnings=warnings,human_review='not_performed'))
        except Exception as error:
            rows.append(dict(id=label['id'],completed=False,error_type=type(error).__name__,matched={key:False for key in label['expected']},execution=run.snapshot()))
        finally:current_execution.reset(binding)
        report=dict(at=datetime.now(timezone.utc).isoformat(),total=len(labels),processed=len(rows),
                    completed=sum(row['completed'] for row in rows),rows=rows,
                    field_exact_match={key:dict(matched=sum(row['matched'][key] for row in rows),total=len(labels)) for key in labels[0]['expected']},
                    label_origin='developer-authored synthetic labels; author-known; exact matching, not independent semantic gold',
                    normalization='set-valued fields ignore whitespace and trailing sentence punctuation only; ordered roles and amount/date exact',
                    source='parsed file text, not prewritten labels',scope='development field assessment; not holdout or production quality')
        destination.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(total=report['total'],completed=report['completed'],fields=report['field_exact_match']),ensure_ascii=True))


if __name__=='__main__':main()
