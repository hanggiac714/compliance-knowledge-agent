"""Preserve this project's pre-volume upload/archive files across container rebuild."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[1]
BACKUP=ROOT/'data/runtime/clean-policy-backup'


def command(*args):
    return subprocess.run(['docker','compose','-f','compose.clean.yml',*args],cwd=ROOT,
        capture_output=True,text=True,encoding='utf-8',check=True).stdout


def main():
    parser=argparse.ArgumentParser();parser.add_argument('mode',choices=['backup','restore']);args=parser.parse_args()
    if args.mode=='backup':
        if (BACKUP/'manifest.json').exists():raise RuntimeError('backup_already_exists_keep_original')
        BACKUP.mkdir(parents=True,exist_ok=True)
        manifest=[]
        for service in ['api','ui']:
            for folder in ['archive','uploads']:
                remote='/app/data/policies/'+folder
                exists=command('exec','-T',service,'python','-c',
                    'from pathlib import Path; print(Path('+repr(remote)+').is_dir())').strip()=='True'
                if not exists:continue
                destination=BACKUP/(service+'-'+folder)
                command('cp',service+':'+remote,str(destination))
                for path in destination.iterdir():
                    if not path.is_file() or path.suffix!='.md':raise RuntimeError('unexpected_source_backup_file')
                    digest=hashlib.sha256(path.read_bytes()).hexdigest()
                    if path.stem!=digest:raise RuntimeError('source_filename_hash_mismatch')
                    manifest.append({'file':str(path.relative_to(BACKUP)),'folder':folder,'sha256':digest})
        (BACKUP/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
        print(json.dumps({'backed_up_files':len(manifest)}))
    else:
        manifest=json.loads((BACKUP/'manifest.json').read_text(encoding='utf-8'))
        for row in manifest:
            path=BACKUP/row['file']
            if row['folder'] not in {'archive','uploads'}:raise RuntimeError('invalid_source_folder')
            if not path.resolve().is_relative_to(BACKUP.resolve()) or hashlib.sha256(path.read_bytes()).hexdigest()!=row['sha256']:
                raise RuntimeError('backup_integrity_failed')
        for row in manifest:
            path=BACKUP/row['file']
            command('cp',str(path),'api:/app/data/policies/'+row['folder']+'/'+path.name)
        print(json.dumps({'restored_files':len(manifest),'backup_retained':True}))


if __name__=='__main__':main()
