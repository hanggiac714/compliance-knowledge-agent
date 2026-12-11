from .relational import runtime_backend
"""Role-gated governance tools shared by FastAPI and Streamlit."""
import os
from datetime import date
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from .admin_api import reviewer
from .backend import build_graph
from .governance import (ImpactRequest, ConflictScanRequest, impact_analysis,
                         conflict_candidates, visible_catalogue, CatalogueBudgetExceeded)
from .governance_store import GovernanceStore, DecisionRequest, StaleEvidence, ReviewConflict
from .settings import ROOT
from .publication_review import ReviewPackageStore, build_review_package
from .admin_api import queue, require_admin
from .contracts import Contract
from .publication_workflow import PublicationWorkflow, ConfirmationRequest, ResumeRequest
from .settings import neo4j_driver, neo4j_database
from .publication_import import lookup_receipt, publish_package, revoke_publication

router = APIRouter(prefix='/governance', tags=['policy-governance'])


class PackageRequest(Contract):
    as_of: date


def package_store():
    return ReviewPackageStore(Path(os.getenv('COMPLIANCE_GOVERNANCE_DB', str(ROOT/'data/runtime/governance.sqlite3'))),backend=runtime_backend())


def workflow_store():
    return PublicationWorkflow(package_store().path,backend=runtime_backend())


def workflow_operation(identity, principal, operation, verify=True):
    require_admin(principal)
    try:
        package = review_package(identity, principal) if verify else package_store().get(identity)
        return operation(package)
    except HTTPException:
        raise
    except KeyError:
        raise HTTPException(status_code=404, detail='publication_workflow_not_found') from None
    except ValueError as error:
        # Only local typed errors; provider and database error messages are never returned.
        raise HTTPException(status_code=409, detail='publication_workflow_state_or_confirmation_invalid') from None
    except Exception:
        raise HTTPException(status_code=503, detail='publication_workflow_unavailable_retry_supported') from None


@router.post('/publication/packages/{identity}/workflow')
def begin_workflow(identity: str, principal=Depends(reviewer)):
    return workflow_operation(identity, principal, lambda package: workflow_store().create(package, principal.subject))


@router.get('/publication/packages/{identity}/workflow')
def workflow_status(identity: str, principal=Depends(reviewer)):
    return workflow_operation(identity, principal, lambda package: workflow_store().get(identity), verify=False)


@router.post('/publication/packages/{identity}/confirm')
def confirm_workflow(identity: str, request: ConfirmationRequest, principal=Depends(reviewer)):
    return workflow_operation(identity, principal, lambda package: workflow_store().confirm(package, principal.subject, request))


@router.post('/publication/packages/{identity}/withdraw')
def withdraw_workflow(identity: str, request: ConfirmationRequest, principal=Depends(reviewer)):
    def run(package):
        driver = neo4j_driver()
        try:
            def revoke(key):
                from .knowledge_store import managed_mode,runtime_store
                if managed_mode() and runtime_store().lookup_receipt(key):
                    raise ValueError('already_formal_committed_recover_receipt_instead')
                return revoke_publication(driver,neo4j_database(),key)
            return workflow_store().withdraw(identity, principal.subject, request,
                revoke)
        finally:
            driver.close()
    return workflow_operation(identity, principal, run, verify=False)


@router.post('/publication/packages/{identity}/recovery-token')
def rotate_workflow_token(identity: str, request: ConfirmationRequest, principal=Depends(reviewer)):
    return workflow_operation(identity, principal, lambda package: workflow_store().rotate_token(identity, principal.subject, request), verify=False)


@router.post('/publication/packages/{identity}/resume')
def resume_workflow(identity: str, request: ResumeRequest, principal=Depends(reviewer)):
    def run(package):
        driver = neo4j_driver()
        try:
            from .knowledge_store import managed_mode,runtime_store
            if managed_mode():
                facts=runtime_store()
                receipt=workflow_store().publish(identity,request.recovery_token,principal.subject,
                    lambda key:review_package(key,principal),
                    lambda checked,lease,actor:facts.commit_release(checked,lease,actor,ROOT),
                    lambda key:facts.lookup_receipt(key) or lookup_receipt(driver,neo4j_database(),key),
                    publisher_has_lease=True)
                return queue().record_governed_publication(package['payload']['job_id'],receipt,
                    package['payload']['approved_digest'],principal.subject)
            receipt = workflow_store().publish(identity, request.recovery_token, principal.subject,
                lambda key: review_package(key, principal),
                lambda checked: publish_package(driver, neo4j_database(), checked, ROOT),
                lambda key: lookup_receipt(driver, neo4j_database(), key))
            return queue().record_governed_publication(package['payload']['job_id'], receipt,
                package['payload']['approved_digest'], principal.subject)
        finally:
            driver.close()
    return workflow_operation(identity, principal, run, verify=False)


class KnowledgeWithdrawal(Contract):
    expected_revision:int
    reason:str=Field(min_length=5,max_length=1000)


def knowledge_operation(principal,operation):
    require_admin(principal)
    from .knowledge_store import managed_mode,runtime_store
    if not managed_mode():raise HTTPException(status_code=409,detail='managed_knowledge_not_enabled')
    try:return operation(runtime_store())
    except KeyError:raise HTTPException(status_code=404,detail='formal_release_not_found') from None
    except ValueError:raise HTTPException(status_code=409,detail='knowledge_revision_or_operation_invalid') from None
    except Exception:raise HTTPException(status_code=503,detail='knowledge_projection_unavailable') from None


@router.get('/knowledge/status')
def knowledge_status(principal=Depends(reviewer)):
    return knowledge_operation(principal,lambda facts:facts.status())


@router.post('/knowledge/projection/run')
def run_projection(principal=Depends(reviewer)):
    def run(facts):
        from .knowledge_projection import process_projection
        driver=neo4j_driver()
        try:return process_projection(facts,driver,neo4j_database())
        finally:driver.close()
    return knowledge_operation(principal,run)


@router.post('/knowledge/rebuild')
def rebuild_projection(principal=Depends(reviewer)):
    return knowledge_operation(principal,lambda facts:facts.rebuild(principal.subject))


@router.get('/knowledge/reconcile')
def reconcile_knowledge(principal=Depends(reviewer)):
    def run(facts):
        from .knowledge_reconciliation import reconcile
        driver=neo4j_driver()
        try:return reconcile(facts,driver,neo4j_database())
        finally:driver.close()
    return knowledge_operation(principal,run)


@router.post('/knowledge/releases/{identity}/withdraw')
def withdraw_knowledge(identity:str,request:KnowledgeWithdrawal,principal=Depends(reviewer)):
    return knowledge_operation(principal,lambda facts:facts.withdraw_latest(identity,principal.subject,request.expected_revision,request.reason))


@router.post('/publication/{job_id}/package')
def prepare_package(job_id: str, request: PackageRequest, principal=Depends(reviewer)):
    require_admin(principal)
    def run(graph):
        try:
            item = queue().get(job_id)
            package = build_review_package(item, graph, ROOT, request.as_of, principal.subject)
            return package_store().put(package)
        except ValueError:
            raise HTTPException(status_code=409, detail='review_package_requires_valid_approved_snapshot') from None
    return with_graph(request.as_of, principal, run)


@router.get('/publication/packages/{identity}')
def review_package(identity: str, principal=Depends(reviewer)):
    # Full admin catalogue snapshots may contain admin-only clauses. Keep the
    # package admin-only until a scoped two-person approval projection is added.
    require_admin(principal)
    try:
        package = package_store().get(identity)
    except KeyError:
        raise HTTPException(status_code=404, detail='not_visible_or_not_found') from None
    except ValueError:
        raise HTTPException(status_code=409, detail='review_package_integrity_failed') from None
    def run(graph):
        try:
            return package_store().verify(identity, queue().get(package['payload']['job_id']), graph, ROOT)
        except ValueError:
            raise HTTPException(status_code=409, detail='review_package_stale_rebuild_required') from None
    return with_graph(date.fromisoformat(package['payload']['as_of']), principal, run)


def store():
    return GovernanceStore(Path(os.getenv('COMPLIANCE_GOVERNANCE_DB', str(ROOT/'data/runtime/governance.sqlite3'))),backend=runtime_backend())


def with_graph(as_of, principal, operation):
    if principal is None or principal.role not in {'compliance', 'admin'}:
        raise HTTPException(status_code=403, detail='governance_reviewer_required')
    graph = None
    try:
        graph = build_graph(as_of, principal.role)
        return operation(graph)
    except KeyError:
        raise HTTPException(status_code=404, detail='not_visible_or_not_found') from None
    except CatalogueBudgetExceeded:
        raise HTTPException(status_code=409, detail='visible_catalogue_budget_exceeded') from None
    except (StaleEvidence, ReviewConflict) as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail='governance_unavailable') from None
    finally:
        if graph is not None and hasattr(graph, 'close'):
            graph.close()


@router.post('/impact')
def impact(request: ImpactRequest, principal=Depends(reviewer)):
    return with_graph(request.as_of, principal, lambda graph: impact_analysis(graph, request))


@router.get('/catalogue')
def catalogue(as_of: date = Query(...), principal=Depends(reviewer)):
    return with_graph(as_of, principal, lambda graph: {'clauses': [
        {'id': c.id, 'title': c.title, 'version_id': c.version_id}
        for c in visible_catalogue(graph).values()]})


@router.post('/conflicts/scan')
def scan(request: ConflictScanRequest, principal=Depends(reviewer)):
    def run(graph):
        report = conflict_candidates(graph, request)
        report['registered_case_ids'] = store().register(report['candidates'])
        return report
    return with_graph(request.as_of, principal, run)


@router.get('/conflicts')
def cases(as_of: date = Query(...), principal=Depends(reviewer)):
    return with_graph(as_of, principal, lambda graph: {'cases': store().list_visible(visible_catalogue(graph), as_of),
                                                      'scope': 'currently_visible_clauses'})


@router.get('/conflicts/{identity}')
def case(identity: str, as_of: date = Query(...), principal=Depends(reviewer)):
    def run(graph):
        item = store().get(identity)
        if item['payload']['as_of'] != str(as_of):
            raise KeyError('case_date_mismatch')
        visible = visible_catalogue(graph)
        store().authorize(item, visible)
        return store().present(item, visible)
    return with_graph(as_of, principal, run)


@router.post('/conflicts/{identity}/decide')
def decide(identity: str, request: DecisionRequest, as_of: date = Query(...), principal=Depends(reviewer)):
    def run(graph):
        if store().get(identity)['payload']['as_of'] != str(as_of):
            raise KeyError('case_date_mismatch')
        return store().decide(identity, request, principal.subject, visible_catalogue(graph))
    return with_graph(as_of, principal, run)
