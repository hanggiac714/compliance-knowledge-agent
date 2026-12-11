"""Run inside independent API container: bootstrap known fixture, measure real extraction."""
from datetime import datetime, timezone
import json
from pathlib import Path
from compliance_agent.contracts import PolicyDataset
from compliance_agent.execution import Execution, current_execution
from compliance_agent.model_extraction import extract_with_model
from compliance_agent.neo4j_importer import import_dataset
from compliance_agent.quality import extraction_quality
from compliance_agent.settings import ROOT, neo4j_driver, neo4j_database


def main():
    directory=ROOT/'data/eval/advanced-v1'
    dataset=PolicyDataset.model_validate_json((directory/'dataset.json').read_text(encoding='utf-8'))
    driver=neo4j_driver()
    try:
        receipt=import_dataset(driver,dataset,ROOT,neo4j_database())
    finally: driver.close()
    wanted={'ADV-CHAIN-0','ADV-CYCLE-A','ADV-CONFLICT-A','ADV-CONFLICT-B','ADV-COMPLEMENT-A',
            'ADV-AMOUNT-A','ADV-SCOPE-A','ADV-VERSION-NEW'}
    labels=json.loads((directory/'extraction-labels.json').read_text(encoding='utf-8'))
    results=[]
    for label in labels:
        if label['id'] not in wanted: continue
        text=(ROOT/label['source_uri']).read_text(encoding='utf-8')
        run=Execution();binding=current_execution.set(run)
        try:
            reviewed=extract_with_model(text)
            quality=extraction_quality(text,label['expected'],reviewed)
            results.append(dict(id=label['id'],completed=True,quality=quality,execution=run.snapshot()))
        except Exception as error:
            results.append(dict(id=label['id'],completed=False,root_cause=type(error).__name__,execution=run.snapshot()))
        finally: current_execution.reset(binding)
    summary={}
    for kind in ['role','material']:
        counts={key:sum(row.get('quality',{}).get('fields',{}).get(kind,{}).get(key,0) for row in results)
                for key in ['true_positive','false_positive','false_negative']}
        # Missing model results retain every expected field as a false negative.
        for row in results:
            if not row['completed']:
                label=next(x for x in labels if x['id']==row['id'])
                counts['false_negative']+=sum(x['kind']==kind for x in label['expected'])
        tp,fp,fn=(counts[k] for k in ['true_positive','false_positive','false_negative'])
        summary[kind]=dict(**counts,precision=tp/(tp+fp) if tp+fp else None,recall=tp/(tp+fn) if tp+fn else None)
    report=dict(at=datetime.now(timezone.utc).isoformat(),total=len(results),completed=sum(r['completed'] for r in results),
                results=results,fields=summary,fixture_import=receipt,
                human_approval='not_performed',label_origin='developer-authored exact role/material labels',
                limitations=['Quote existence does not establish semantic correctness.',
                             'No independent human gold; no amount-operator or approval-order accuracy claim.',
                             'Bootstrap known synthetic fixture via offline importer, not automatic production publication.'])
    (ROOT/'reports/advanced-extraction-quality.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(total=report['total'],completed=report['completed'],fields=summary),ensure_ascii=True))


if __name__=='__main__': main()
