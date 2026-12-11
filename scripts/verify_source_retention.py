"""Run inside either clean service after recreation to verify archived source retention."""
import hashlib
import json
from compliance_agent import admin_api
from compliance_agent.settings import ROOT
from compliance_agent.provenance import validate_provenance
from compliance_agent.contracts import PolicyDataset


def main():
    q=admin_api.queue()
    manifest=[]
    checks={'published_job_exists':False,'all_snapshots_have_original_source':True,'all_upload_filenames_match_content':True}
    for row in q.list_jobs():
        item=q.get(row['id'])
        if item['state']=='published':checks['published_job_exists']=True
        data=PolicyDataset.model_validate(item['approved'] or item['snapshot'])
        errors=validate_provenance(data,ROOT)
        checks['all_snapshots_have_original_source'] &= not bool(errors)
        manifest.append({'job_id':row['id'],'state':row['state'],'source_valid':not bool(errors),
            'document_hashes':sorted(doc.sha256 for doc in data.documents)})
    for path in (ROOT/'data/policies/uploads').glob('*.md'):
        checks['all_upload_filenames_match_content'] &= path.stem==hashlib.sha256(path.read_bytes()).hexdigest()
    report={'passed':all(checks.values()),'checks':checks,'jobs':manifest,
        'scope':'run after container recreation; verify actual archived source hashes, line text and approved facts',
        'limitations':['Does not test deleting named volumes; down -v intentionally removes data.']}
    (ROOT/'reports/source-retention.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))
    if not report['passed']:raise SystemExit(1)


if __name__=='__main__':main()
