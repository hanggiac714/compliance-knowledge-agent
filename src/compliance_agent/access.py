"""Small project-local token registry. Only hashes are read by the service."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from .settings import ROOT


@dataclass(frozen=True)
class Principal:
    subject: str
    role: str


def principal_from_token(token):
    if not isinstance(token,str) or not token or len(token)>512:
        return None
    configured = os.getenv('COMPLIANCE_IDENTITIES_JSON')
    try:
        if configured:
            registry=json.loads(configured)
        else:
            path=ROOT/'data/runtime/identities.json'
            registry=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        record=registry.get(hashlib.sha256(token.encode()).hexdigest())
        if not record or record.get('role') not in {'employee','compliance','admin'} or not record.get('subject'):
            return None
        return Principal(record['subject'],record['role'])
    except (OSError,ValueError,TypeError):
        return None
