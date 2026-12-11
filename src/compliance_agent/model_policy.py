"""Versioned primary-model profile. Secrets and endpoint never enter repr/logs."""
from dataclasses import dataclass,field
import hashlib
import json
import os
from urllib.parse import urlsplit
from .settings import load_project_env


class ModelConfigurationError(ValueError):pass


@dataclass(frozen=True)
class ModelProfile:
    base:str=field(repr=False)
    key:str=field(repr=False)
    model:str=field(repr=False)
    revision:str
    timeout:float
    retry_base:float
    identity:str

    @classmethod
    def load(cls):
        load_project_env()
        base=os.getenv('COMPLIANCE_LLM_BASE_URL','').rstrip('/');key=os.getenv('COMPLIANCE_LLM_API_KEY','');model=os.getenv('COMPLIANCE_LLM_MODEL','')
        parsed=urlsplit(base)
        if not base or not key or not model:raise ModelConfigurationError('project_model_not_configured')
        if parsed.scheme not in {'http','https'} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ModelConfigurationError('invalid_project_model_url')
        revision=os.getenv('COMPLIANCE_LLM_CONFIG_REVISION','local-primary-v1')
        try:
            timeout=float(os.getenv('COMPLIANCE_LLM_TIMEOUT_SECONDS','30'))
            retry_base=float(os.getenv('COMPLIANCE_LLM_RETRY_BASE_SECONDS','.2'))
        except ValueError:raise ModelConfigurationError('invalid_model_time_policy') from None
        if not .05<=timeout<=45 or not 0<=retry_base<=2 or not revision or len(revision)>80:
            raise ModelConfigurationError('invalid_model_time_policy')
        identity=hashlib.sha256(json.dumps([base,model,revision,hashlib.sha256(key.encode()).hexdigest()]).encode()).hexdigest()
        return cls(base,key,model,revision,timeout,retry_base,identity)
