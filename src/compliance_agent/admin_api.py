from .relational import runtime_backend
"""Authenticated review surface. Employee requests never receive queue source text."""
from pathlib import Path
from typing import Literal
import hashlib
from fastapi import APIRouter,Header,HTTPException,Depends,Query
from datetime import date
from pydantic import Field
from .access import principal_from_token
from .contracts import Contract,Clause,PolicyVersion
from .ingestion import IngestionQueue,draft_document
from .settings import ROOT,load_project_env,neo4j_driver,neo4j_database
from .neo4j_importer import import_dataset

router=APIRouter(prefix='/admin')


def reviewer(x_compliance_token:str|None=Header(default=None)):
    principal=principal_from_token(x_compliance_token)
    if principal is None:
        raise HTTPException(status_code=401,detail='identity_required')
    if principal.role not in {'compliance','admin'}:
        raise HTTPException(status_code=403,detail='reviewer_role_required')
    return principal


def queue():
    import os
    return IngestionQueue(Path(os.getenv('COMPLIANCE_INGESTION_DB',str(ROOT/'data/runtime/ingestion.sqlite3'))),ROOT,backend=runtime_backend())


def require_admin(principal):
    if principal.role!='admin':
        raise HTTPException(status_code=403,detail='admin_role_required')


@router.get('/model/status')
def model_status(principal=Depends(reviewer)):
    require_admin(principal)
    from .model_policy import ModelProfile
    from .model_circuit import CircuitStore
    try:
        profile=ModelProfile.load()
        return dict(config_id=profile.identity,config_revision=profile.revision,protocol='chat_completions_json',
            timeout_seconds=profile.timeout,max_transport_attempts=3,circuit=CircuitStore().status(profile.identity))
    except Exception:raise HTTPException(status_code=503,detail='model_policy_not_ready') from None


@router.get('/release/status')
def release_status(principal=Depends(reviewer)):
    require_admin(principal)
    from .release_artifact import status
    try:return status()
    except Exception:raise HTTPException(status_code=503,detail='release_inspection_unavailable') from None


@router.get('/operations/metrics')
def operational_metrics(principal=Depends(reviewer)):
    require_admin(principal)
    from .observability import enabled
    if not enabled():raise HTTPException(status_code=409,detail='observability_not_enabled')
    from .operations import metrics
    try:return metrics()
    except Exception:raise HTTPException(status_code=503,detail='operational_metrics_unavailable') from None


@router.get('/operations/traces/{identity}')
def operational_trace(identity:str,principal=Depends(reviewer)):
    require_admin(principal)
    from .observability import read_trace,enabled
    if not enabled():raise HTTPException(status_code=409,detail='observability_not_enabled')
    try:return read_trace(identity)
    except ValueError:raise HTTPException(status_code=400,detail='invalid_trace_id') from None
    except Exception:raise HTTPException(status_code=503,detail='trace_export_unavailable') from None


class IntakeRequest(Contract):
    text:str=Field(min_length=1,max_length=200000)
    policy_id:str=Field(min_length=1,max_length=100)
    version_id:str=Field(min_length=1,max_length=100)
    effective_from:date
    matter:str=Field(min_length=1,max_length=100)
    allowed_roles:list[Literal['employee','compliance']]=Field(default_factory=lambda:['employee','compliance'],min_length=1)


class ReviewRequest(Contract):
    clause:Clause
    reason: str = Field(default='',max_length=2000)


class CancelRequest(Contract):
    reason: str = Field(min_length=3,max_length=1000)


@router.post('/jobs/{job_id}/dispatch')
def dispatch_job(job_id:str,principal=Depends(reviewer)):
    require_admin(principal)
    try:
        item=queue().dispatch(job_id,principal.subject)
        return dict(id=job_id,state=item['state'],managed=True)
    except ValueError:raise HTTPException(status_code=409,detail='job_not_dispatchable') from None


@router.post('/jobs/{job_id}/cancel')
def cancel_job(job_id:str,request:CancelRequest,principal=Depends(reviewer)):
    require_admin(principal)
    try:
        item=queue().cancel(job_id,principal.subject,request.reason)
        return dict(id=job_id,state=item['state'],cancel_requested=True)
    except ValueError:raise HTTPException(status_code=409,detail='job_not_cancellable') from None


class FileIntakeRequest(Contract):
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=1, max_length=2796204)
    policy_id: str = Field(min_length=1, max_length=100)
    version_id: str = Field(min_length=1, max_length=100)
    effective_from: date
    matter: str = Field(min_length=1, max_length=100)
    allowed_roles: list[Literal['employee','compliance']] = Field(default_factory=lambda:['employee','compliance'],min_length=1)


class QueuedFileRequest(FileIntakeRequest):
    extract_after_parse: bool = True


@router.post('/intake/file/queue')
def queue_file(request:QueuedFileRequest,principal=Depends(reviewer)):
    import base64
    import binascii
    from .document_intake import DocumentError
    require_admin(principal)
    try:
        raw=base64.b64decode(request.content_base64,validate=True)
        version=PolicyVersion(id=request.version_id,policy_id=request.policy_id,effective_from=request.effective_from,status='active')
        item=queue().register_file(request.filename,raw,version,request.matter,request.allowed_roles,principal.subject,
                                   extract_after_parse=request.extract_after_parse)
        return dict(job_id=item['id'],state=item['state'],task_kind='file_parse',managed=True,
                    extract_after_parse=item['snapshot']['extract_after_parse'])
    except binascii.Error:raise HTTPException(status_code=422,detail='invalid_file_base64') from None
    except DocumentError as error:raise HTTPException(status_code=422,detail=error.code) from None
    except ValueError:raise HTTPException(status_code=422,detail='invalid_file_queue_request') from None


@router.post('/intake/file')
def intake_file(request:FileIntakeRequest, principal=Depends(reviewer)):
    import base64
    import binascii
    from .document_intake import store_file, DocumentError
    require_admin(principal)
    try:
        raw = base64.b64decode(request.content_base64, validate=True)
        version = PolicyVersion(id=request.version_id,policy_id=request.policy_id,
                                effective_from=request.effective_from,status='active')
        data, metadata = store_file(ROOT,request.filename,raw,version,request.matter)
        data = data.model_copy(update={'clauses':[c.model_copy(update={'allowed_roles':request.allowed_roles}) for c in data.clauses]})
        return dict(jobs=queue().register(data),state='queued',source=dict(
            original_sha256=metadata['original_sha256'],format=metadata['format'],blocks=len(metadata['blocks'])),
            warnings=metadata['warnings'],review_required=True)
    except binascii.Error:
        raise HTTPException(status_code=422,detail='invalid_file_base64') from None
    except DocumentError as error:
        raise HTTPException(status_code=422,detail=error.code) from None
    except ValueError:
        raise HTTPException(status_code=422,detail='invalid_policy_file') from None


@router.get('/jobs')
def jobs(principal=Depends(reviewer)):
    return {'jobs':queue().list_jobs()}


@router.get('/jobs/{job_id}')
def job(job_id:str,principal=Depends(reviewer)):
    try:return queue().get(job_id)
    except KeyError:raise HTTPException(status_code=404,detail='unknown_job') from None


def source_bytes(job_id, principal):
    # Also used by the in-process workbench: validate role without relying on
    # FastAPI dependency resolution, and verify source integrity before reading.
    if principal.role not in {'admin','compliance'}:
        raise HTTPException(status_code=403,detail='reviewer_role_required')
    from .contracts import PolicyDataset
    from .provenance import validate_provenance
    item=queue().get(job_id)
    if item['task_kind']=='file_parse':
        try:
            path,raw=queue().file_source(item['snapshot'])
            return path.name,raw
        except ValueError:raise HTTPException(status_code=409,detail='source_integrity_failed') from None
    data=PolicyDataset.model_validate(item['snapshot'])
    if validate_provenance(data,ROOT):
        raise HTTPException(status_code=409,detail='source_integrity_failed')
    document=data.documents[0]
    path=ROOT/(document.original_uri or document.uri)
    return path.name,path.read_bytes()


@router.get('/jobs/{job_id}/source')
def original_source(job_id:str,principal=Depends(reviewer)):
    from fastapi.responses import Response
    try:
        filename,raw=source_bytes(job_id,principal)
        return Response(raw,media_type='application/octet-stream',headers={'Content-Disposition':'attachment; filename="'+filename+'"',
            'X-Content-Type-Options':'nosniff'})
    except KeyError:
        raise HTTPException(status_code=404,detail='unknown_job') from None


@router.post('/intake')
def intake(request:IntakeRequest,principal=Depends(reviewer)):
    require_admin(principal)
    version=PolicyVersion(id=request.version_id,policy_id=request.policy_id,
                          effective_from=request.effective_from,status='active')
    digest=hashlib.sha256(request.text.encode()).hexdigest()
    path=ROOT/'data/policies/uploads'/(digest+'.md')
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.exists():path.write_bytes(request.text.encode())
    try:
        data=draft_document(ROOT,path,version,request.matter)
        data=data.model_copy(update={'clauses':[c.model_copy(update={'allowed_roles':request.allowed_roles}) for c in data.clauses]})
        return {'jobs':queue().register(data),'state':'queued'}
    except ValueError:
        raise HTTPException(status_code=422,detail='invalid_policy_document') from None


@router.get('/jobs/{job_id}/history')
def history(job_id:str,principal=Depends(reviewer)):
    try:return queue().history(job_id)
    except KeyError:raise HTTPException(status_code=404,detail='unknown_job') from None


@router.get('/jobs/{job_id}/replay')
def replay(job_id:str,attempt:int|None=Query(default=None,ge=1),principal=Depends(reviewer)):
    try:return queue().replay(job_id,attempt)
    except KeyError:raise HTTPException(status_code=404,detail='unknown_job_or_attempt') from None
    except ValueError:raise HTTPException(status_code=409,detail='attempt_has_no_extraction_result') from None


@router.post('/process')
def process(limit:int=Query(default=1,ge=1,le=5),principal=Depends(reviewer)):
    import os
    from .model_extraction import extract_with_model
    require_admin(principal)
    load_project_env()
    if not all(os.getenv(k) for k in ['COMPLIANCE_LLM_BASE_URL','COMPLIANCE_LLM_API_KEY','COMPLIANCE_LLM_MODEL']):
        raise HTTPException(status_code=409,detail='project_model_configuration_required')
    return {'results':queue().process(extract_with_model,limit=limit)}


@router.post('/jobs/{job_id}/approve')
def approve(job_id:str,request:ReviewRequest,principal=Depends(reviewer)):
    try:
        item=queue().approve(job_id,request.clause,principal.subject,request.reason)
        return {'id':item['id'],'state':item['state'],'reviewer':item['reviewer']}
    except KeyError:raise HTTPException(status_code=404,detail='unknown_job') from None
    except ValueError:raise HTTPException(status_code=409,detail='invalid_or_stale_review') from None


@router.post('/jobs/{job_id}/process')
def process_job(job_id:str,principal=Depends(reviewer)):
    import os
    from .model_extraction import extract_with_model
    require_admin(principal)
    load_project_env()
    tasks=queue()
    try:item=tasks.get(job_id)
    except KeyError:raise HTTPException(status_code=404,detail='unknown_job') from None
    if item['task_kind']=='extraction' and not all(os.getenv(k) for k in ['COMPLIANCE_LLM_BASE_URL','COMPLIANCE_LLM_API_KEY','COMPLIANCE_LLM_MODEL']):
        raise HTTPException(status_code=409,detail='project_model_configuration_required')
    result=tasks.process(extract_with_model,limit=1,job_id=job_id)
    if not result:raise HTTPException(status_code=409,detail='target_job_not_queued_or_attempts_exhausted')
    return {'results':result}


@router.post('/jobs/{job_id}/reject')
def reject(job_id:str,principal=Depends(reviewer)):
    try:queue().reject(job_id,principal.subject)
    except ValueError:raise HTTPException(status_code=409,detail='job_not_pending_review') from None
    return {'state':'rejected'}


@router.post('/jobs/{job_id}/retry')
def retry(job_id:str,principal=Depends(reviewer)):
    try:queue().retry(job_id,principal.subject)
    except ValueError:raise HTTPException(status_code=409,detail='job_not_retryable') from None
    return {'state':'queued'}


@router.post('/jobs/{job_id}/publish')
def publish(job_id:str,principal=Depends(reviewer)):
    require_admin(principal)
    # Never let the former convenience endpoint bypass the governed workflow.
    try:
        item=queue().get(job_id)
    except KeyError:
        raise HTTPException(status_code=404,detail='unknown_job') from None
    if item['state']=='published':
        return item['published']
    raise HTTPException(status_code=409,detail='governed_workflow_and_two_confirmations_required')
