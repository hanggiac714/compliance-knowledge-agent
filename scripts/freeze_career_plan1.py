"""Bind Plan1 candidate code/data/evidence before its first holdout invocation."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]


def main():
    target=ROOT/'reports/career-plan1-freeze.json'
    if target.exists():raise RuntimeError('freeze_exists_preserve_it')
    if (ROOT/'reports/career-plan1-holdout-first-exposure.json').exists():raise RuntimeError('holdout_already_exposed')
    reports=['career-file-intake-live.json','career-file-intake-browser.json','career-review-flow.json',
             'career-extraction-quality.json','career-dev-model-initial.json','career-fresh-deployment.json']
    values={name:json.loads((ROOT/'reports'/name).read_text(encoding='utf-8')) for name in reports}
    for name in ['career-file-intake-live.json','career-file-intake-browser.json','career-review-flow.json','career-fresh-deployment.json']:
        assert values[name]['passed'],name
    extraction=values['career-extraction-quality.json']
    assert extraction['processed']==extraction['total']==20
    assert sum(v['matched'] for v in extraction['field_exact_match'].values())/sum(v['total'] for v in extraction['field_exact_match'].values())>=0.85
    dev=values['career-dev-model-initial.json']
    assert dev['processed']==dev['total']==80 and dev['passed']/dev['total']>=0.85
    assert all(not row.get('access_violation') and not row.get('unbacked_exemption') for row in dev['rows'])
    tests=ET.parse(ROOT/'reports/career-plan1-final-tests.xml').getroot().find('testsuite')
    assert tests is not None and tests.attrib['failures']=='0' and tests.attrib['errors']=='0'
    files=set()
    for directory in ['src','scripts','data/eval/career-v1','data/entities','data/policies/raw']:
        files.update(path for path in (ROOT/directory).rglob('*') if path.is_file() and path.suffix in {'.py','.json','.jsonl','.md','.txt','.pdf','.docx','.doc'})
    files.update(ROOT/name for name in ['app.py','Dockerfile','compose.clean.yml','compose.career.yml','compose.career-acceptance.yml',
                    'requirements-linux.lock.txt','data/policies/sample_policies.json'])
    hashes={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(files)}
    fingerprint=hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest()
    image=subprocess.run(['docker','image','inspect','compliance-agent:career-v1','--format','{{.Id}}'],cwd=ROOT,capture_output=True,text=True,check=True).stdout.strip()
    check_code="import json,hashlib,sys; from pathlib import Path; names=json.load(sys.stdin); print(json.dumps({name:hashlib.sha256(Path(name).read_bytes()).hexdigest() if Path(name).is_file() else None for name in names}))"
    result=subprocess.run(['docker','compose','-f','compose.clean.yml','-f','compose.career.yml','exec','-T','api','python','-c',check_code],
                          cwd=ROOT,input=json.dumps(list(hashes)),capture_output=True,text=True,check=True)
    actual=json.loads(result.stdout)
    different=[name for name,digest in hashes.items() if actual.get(name)!=digest]
    if different:raise RuntimeError('running_candidate_files_mismatch:'+','.join(different))
    with zipfile.ZipFile(ROOT/'data/runtime/releases/career-plan1-source.zip','x',zipfile.ZIP_DEFLATED) as archive:
        for p in sorted(files):archive.write(p,p.relative_to(ROOT).as_posix())
    report=dict(at=datetime.now(timezone.utc).isoformat(),source_fingerprint=fingerprint,source_files=hashes,image_id=image,
                evidence_files={name:hashlib.sha256((ROOT/'reports'/name).read_bytes()).hexdigest() for name in reports},
                holdout='40 author-known synthetic tasks; first run only after this freeze; failures retained',
                existing_freezes='midlevel-v1 and advanced-v1 retained as history')
    with target.open('x',encoding='utf-8') as handle:json.dump(report,handle,ensure_ascii=False,indent=2)
    print(json.dumps(dict(source_fingerprint=fingerprint,files=len(hashes),image_id=image)))


if __name__=='__main__':main()
