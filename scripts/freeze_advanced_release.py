"""New advanced freeze, separate from the historical middle-level release gate."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

ROOT=Path(__file__).resolve().parents[1]


def main():
    destination=ROOT/'reports/advanced-release-freeze.json'
    if destination.exists():raise RuntimeError('freeze_exists_do_not_overwrite')
    required=['advanced-recovery.json','advanced-workflow-browser.json','advanced-execution-live.json',
              'advanced-execution-browser.json','advanced-extraction-quality.json','advanced-eval-dev-neo4j.json']
    evidence={name:json.loads((ROOT/'reports'/name).read_text(encoding='utf-8')) for name in required}
    for name in required[:4]:assert evidence[name]['passed'],name
    assert evidence['advanced-eval-dev-neo4j.json']['passed']==evidence['advanced-eval-dev-neo4j.json']['total']
    assert evidence['advanced-extraction-quality.json']['completed']==evidence['advanced-extraction-quality.json']['total']
    files=set()
    for folder in ['src','scripts','data/entities','data/policies/raw','data/eval/advanced-v1']:
        files.update(p for p in (ROOT/folder).rglob('*') if p.is_file() and p.suffix in {'.py','.md','.json','.jsonl'})
    files.update(ROOT/name for name in ['app.py','Dockerfile','compose.clean.yml','requirements-linux.lock.txt','data/policies/sample_policies.json'])
    hashes={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(files)}
    fingerprint=hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest()
    image=subprocess.run(['docker','image','inspect','compliance-agent:advanced-v1','--format','{{.Id}}'],
                         cwd=ROOT,capture_output=True,text=True,check=True).stdout.strip()
    for service in ['api','ui']:
        container=subprocess.run(['docker','compose','-f','compose.clean.yml','-f','compose.advanced.yml','ps','-q',service],
                                 cwd=ROOT,capture_output=True,text=True,check=True).stdout.strip()
        running_image=subprocess.run(['docker','inspect','--format','{{.Image}}',container],
                                     cwd=ROOT,capture_output=True,text=True,check=True).stdout.strip()
        assert running_image==image,'running_image_not_frozen_candidate'
    report=dict(at=datetime.now(timezone.utc).isoformat(),source_fingerprint=fingerprint,source_files=hashes,image_id=image,
                evidence_files={name:hashlib.sha256((ROOT/'reports'/name).read_bytes()).hexdigest() for name in required},
                exclusion='Credentials/runtime/private uploads excluded. Documentation may be finalized after evaluation.',
                holdout_policy='New 8 author-known synthetic scenarios; first execution after freeze, retain failures.')
    archive=ROOT/'data/runtime/releases/advanced-v1-source.zip'
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as output:
        for path in sorted(files):output.write(path,path.relative_to(ROOT).as_posix())
    with destination.open('x',encoding='utf-8') as output:json.dump(report,output,ensure_ascii=False,indent=2)
    print(json.dumps(dict(source_fingerprint=fingerprint,image_id=image,file_count=len(hashes)),ensure_ascii=True))


if __name__=='__main__':main()
