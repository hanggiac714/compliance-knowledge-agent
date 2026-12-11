"""Known synthetic uploads through authenticated HTTP; no existing jobs processed."""
import base64
import hashlib
import json
import os
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from verify_clean_deployment import command

ROOT=Path(__file__).resolve().parents[1]


def request(path,payload=None,token=None,raw=False):
    headers={'Content-Type':'application/json'}
    if token:headers['X-Compliance-Token']=token
    base=os.getenv('COMPLIANCE_VERIFY_BASE_URL','http://127.0.0.1:8018')
    if base not in {'http://127.0.0.1:8018','http://127.0.0.1:8038'}:raise ValueError('verification_base_not_allowed')
    req=Request(base+path,data=json.dumps(payload).encode() if payload is not None else None,headers=headers)
    try:
        with urlopen(req,timeout=90) as response:return response.status,response.read() if raw else json.load(response)
    except HTTPError as error:return error.code,json.load(error)


def main():
    tokens=json.loads(command('exec','-T','api','python','-c',"from pathlib import Path; print(Path('data/runtime/access-tokens.local.json').read_text())"))
    labels=json.loads((ROOT/'data/eval/career-v1/extraction-labels.json').read_text(encoding='utf-8'))[:12]
    rows=[];checks={}
    for label in labels:
        path=ROOT/label['source_uri'];raw=path.read_bytes()
        payload=dict(filename=path.name,content_base64=base64.b64encode(raw).decode(),policy_id='POL-FILE-'+label['id'],
                     version_id='VER-FILE-'+label['id'],effective_from='2026-01-01',matter=label['matter'])
        status,result=request('/admin/intake/file',payload,tokens['admin'])
        row=dict(id=label['id'],format=path.suffix,uploaded=status==200)
        if status==200:
            again,repeat=request('/admin/intake/file',payload,tokens['admin'])
            job=result['jobs'][0]
            code,item=request('/admin/jobs/'+job,token=tokens['compliance'])
            code_original,original=request('/admin/jobs/'+job+'/source',token=tokens['compliance'],raw=True)
            row.update(jobs=result['jobs'],duplicate_idempotent=again==200 and repeat['jobs']==result['jobs'],
                       snapshot_available=code==200 and item['state']=='queued',
                       original_download_exact=code_original==200 and hashlib.sha256(original).hexdigest()==hashlib.sha256(raw).hexdigest(),
                       location=item['snapshot']['clauses'][0]['location'],warnings=result['warnings'])
        else:row['error']=result
        rows.append(row)
    checks['twelve_files_supported']=len(rows)==12 and all(row['uploaded'] for row in rows)
    checks['all_duplicates_idempotent']=all(row.get('duplicate_idempotent') for row in rows)
    checks['all_originals_download_exact']=all(row.get('original_download_exact') for row in rows)
    checks['all_queued_not_published']=all(row.get('snapshot_available') for row in rows)
    job=next(row['jobs'][0] for row in rows if row.get('jobs'))
    checks['employee_original_denied']=request('/admin/jobs/'+job+'/source',token=tokens['employee'])[0]==403
    checks['reviewer_upload_denied']=request('/admin/intake/file',payload,tokens['compliance'])[0]==403
    for filename,expected in [('scanned.pdf','pdf_scanned_or_empty_page_requires_ocr'),('broken.docx','invalid_docx_document'),('legacy.doc','unsupported_file_format')]:
        source=ROOT/'data/eval/career-v1/invalid'/filename
        code,error=request('/admin/intake/file',payload|dict(filename=filename,content_base64=base64.b64encode(source.read_bytes()).decode()),tokens['admin'])
        checks[filename+'_explicit_rejection']=code==422 and error.get('detail')==expected
    report=dict(passed=all(checks.values()),checks=checks,rows=rows,
                scope='12 known synthetic files, 3 per supported format; no model quality claim; existing queue not processed')
    (ROOT/'reports/career-file-intake-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(passed=report['passed'],checks=checks,files=len(rows)),ensure_ascii=True))
    assert report['passed']


if __name__=='__main__':main()
