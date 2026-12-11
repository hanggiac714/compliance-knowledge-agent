"""Download pinned public ONNX weights into this project only; no shared cache."""
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

ROOT=Path(__file__).resolve().parents[1]
REPO='Xenova/bge-small-zh-v1.5'
REVISION='75c43b069aac4d136ba6bc1122f995fedcfd2781'
FILES=['onnx/model_quantized.onnx','tokenizer.json']


def main():
    folder=ROOT/'.models/bge-small-zh-v1.5'
    folder.mkdir(parents=True,exist_ok=True)
    entries={}
    pinned=json.loads((ROOT/'data/entities/semantic_model.json').read_text(encoding='utf-8'))
    for name in FILES:
        target=folder/name
        target.parent.mkdir(parents=True,exist_ok=True)
        if not target.exists():
            temporary=target.with_suffix(target.suffix+'.partial')
            for attempt in range(3):
                try:
                    with urlopen(f'https://huggingface.co/{REPO}/resolve/{REVISION}/{name}',timeout=45) as response,temporary.open('wb') as output:
                        while chunk:=response.read(1024*1024):output.write(chunk)
                    temporary.replace(target)
                    break
                except Exception:
                    if temporary.exists():temporary.unlink()
                    if attempt==2:raise RuntimeError('model_download_failed:'+name) from None
            print('DOWNLOADED',name,flush=True)
        entries[name]={'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'bytes':target.stat().st_size}
        if entries[name]!=pinned['files'][name]:raise RuntimeError('pinned_model_hash_mismatch:'+name)
    manifest={'source_model':'BAAI/bge-small-zh-v1.5','conversion_repo':REPO,'revision':REVISION,
        'pooling':'CLS normalized','runtime':'onnxruntime CPU int8','files':entries}
    (folder/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print('PROJECT_SEMANTIC_MODEL_READY',sum(e['bytes'] for e in entries.values()),flush=True)

if __name__=='__main__':main()
