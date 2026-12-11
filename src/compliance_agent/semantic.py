"""Local pretrained BGE embeddings. No remote inference or user-query logging."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
from threading import Lock
from .settings import ROOT,load_project_env


class LocalSemanticEncoder:
    def __init__(self,folder):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.np=np
        self.folder=Path(folder)
        manifest=json.loads((self.folder/'manifest.json').read_text(encoding='utf-8'))
        pinned=json.loads((ROOT/'data/entities/semantic_model.json').read_text(encoding='utf-8'))
        if manifest['revision']!=pinned['revision'] or manifest['files']!=pinned['files']:
            raise ValueError('semantic_model_manifest_does_not_match_pinned_release')
        if manifest.get('source_model')!='BAAI/bge-small-zh-v1.5' or manifest.get('pooling')!='CLS normalized':
            raise ValueError('unsupported_semantic_model')
        for name in ['onnx/model_quantized.onnx','tokenizer.json']:
            path=self.folder/name
            if hashlib.sha256(path.read_bytes()).hexdigest()!=manifest['files'][name]['sha256']:
                raise ValueError('semantic_model_integrity_failed')
        self.revision=manifest['revision']
        self.tokenizer=Tokenizer.from_file(str(self.folder/'tokenizer.json'))
        self.tokenizer.enable_truncation(max_length=128)
        self.tokenizer.enable_padding()
        options=ort.SessionOptions()
        options.intra_op_num_threads=2
        options.inter_op_num_threads=1
        self.session=ort.InferenceSession(str(self.folder/'onnx/model_quantized.onnx'),options,providers=['CPUExecutionProvider'])
        self.lock=Lock()

    def encode(self,texts):
        if not texts or len(texts)>64 or any(not isinstance(t,str) or len(t)>4000 for t in texts):
            raise ValueError('invalid_semantic_batch')
        with self.lock:
            encoded=self.tokenizer.encode_batch(texts)
        arrays={'input_ids':self.np.asarray([e.ids for e in encoded],dtype='int64'),
                'attention_mask':self.np.asarray([e.attention_mask for e in encoded],dtype='int64'),
                'token_type_ids':self.np.asarray([e.type_ids for e in encoded],dtype='int64')}
        inputs={item.name:arrays[item.name] for item in self.session.get_inputs()}
        vectors=self.session.run(None,inputs)[0]
        if vectors.ndim==3:vectors=vectors[:,0,:]
        norms=self.np.linalg.norm(vectors,axis=1,keepdims=True)
        if not self.np.isfinite(vectors).all() or self.np.any(norms<=0):
            raise ValueError('invalid_semantic_vectors')
        return vectors/norms

    @lru_cache(maxsize=32)
    def documents(self,entries):
        return self.encode([text for _,text in entries])

    def rank(self,question,entries):
        entries=tuple(sorted(entries))
        if not entries:return []
        scores=self.documents(entries)@self.encode([question])[0]
        return sorted([{'matter':matter,'score':round(float(score),6)} for (matter,_),score in zip(entries,scores)],
                      key=lambda c:(-c['score'],c['matter']))


@lru_cache(maxsize=2)
def encoder_for(folder):
    return LocalSemanticEncoder(folder)


def semantic_enabled():
    load_project_env()
    return os.getenv('COMPLIANCE_SEMANTIC_BACKEND','off').lower()=='local'


def resolve_semantically(question,clauses):
    """Only names and descriptions from the already authorized dated clauses."""
    groups={}
    for clause in clauses:
        for matter in clause.applies_to:
            groups.setdefault(matter,[]).append(clause.title)
    profiles=json.loads((ROOT/'data/entities/semantic_profiles.json').read_text(encoding='utf-8'))['profiles']
    entries=[(matter,matter+'：'+profiles.get(matter,'；'.join(sorted(set(titles))))) for matter,titles in groups.items()]
    accept=float(os.getenv('COMPLIANCE_SEMANTIC_ACCEPT','0.64'))
    margin=float(os.getenv('COMPLIANCE_SEMANTIC_MARGIN','0.06'))
    reject=float(os.getenv('COMPLIANCE_SEMANTIC_REJECT','0.62'))
    if not 0<=reject<=accept<=1 or not 0<=margin<=.5:raise ValueError('invalid_semantic_thresholds')
    folder=os.getenv('COMPLIANCE_SEMANTIC_MODEL_DIR',str(ROOT/'.models/bge-small-zh-v1.5'))
    encoder=encoder_for(folder)
    ranked=encoder.rank(question,entries)
    top=ranked[0]['score'] if ranked else -1
    gap=top-ranked[1]['score'] if len(ranked)>1 else 1
    decision='matched' if top>=accept and gap>=margin else 'clarify' if top>=reject else 'unknown'
    return {'method':'bge_onnx_cpu','revision':encoder.revision,'decision':decision,
            'candidates':ranked[:3],'threshold':accept,'reject_threshold':reject,'margin_required':margin,
            'actual_margin':round(gap,6),'matter':ranked[0]['matter'] if decision=='matched' else None}
