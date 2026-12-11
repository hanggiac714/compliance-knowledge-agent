"""Bounded primary transport with shared circuit, retry and execution budgets."""
import json
import os
import random
import time
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError,URLError
from .settings import load_project_env
from .model_policy import ModelProfile,ModelConfigurationError
from .model_circuit import CircuitStore,CircuitOpen


class ModelRequestError(ValueError):pass
class ModelCircuitOpen(ModelRequestError):pass
class ModelOutputError(ValueError):pass
class ModelTransportError(ConnectionError):
    def __init__(self,kind,status=None,retry_after=0):
        self.kind=kind;self.status=status;self.retry_after=retry_after
        super().__init__('model_'+kind)


class NoModelRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def configured():
    load_project_env()
    return all(bool(os.getenv(k)) for k in ['COMPLIANCE_LLM_BASE_URL','COMPLIANCE_LLM_API_KEY','COMPLIANCE_LLM_MODEL'])


def _once(profile,system,user,max_tokens,timeout):
    payload={'model':profile.model,'temperature':0,'max_tokens':max_tokens,
        'messages':[{'role':'system','content':system},{'role':'user','content':user}]}
    request=Request(profile.base+'/chat/completions',data=json.dumps(payload,ensure_ascii=False).encode('utf-8'),
        headers={'Content-Type':'application/json','Authorization':'Bearer '+profile.key})
    try:
        with build_opener(NoModelRedirect()).open(request,timeout=timeout) as response:
            raw=response.read(2*1024*1024+1)
    except HTTPError as error:
        status=error.code
        try:retry_after=min(max(float(error.headers.get('Retry-After','0')),0),5)
        except (ValueError,TypeError):retry_after=0
        error.close()
        if status in {408,429} or status>=500:
            raise ModelTransportError('rate_limited' if status==429 else 'upstream_unavailable',status,retry_after) from None
        raise ModelRequestError('model_request_rejected') from None
    except (TimeoutError,OSError,URLError) as error:
        timeout_error=isinstance(error,TimeoutError) or isinstance(getattr(error,'reason',None),TimeoutError)
        raise ModelTransportError('timeout' if timeout_error else 'network_unavailable') from None
    if len(raw)>2*1024*1024:raise ModelOutputError('model_response_too_large')
    from .execution import check,record_usage
    try:
        check();body=json.loads(raw)
        if not isinstance(body,dict):raise ValueError()
        record_usage(body.get('usage'),profile.identity)
        choice=body['choices'][0]
        if choice.get('finish_reason') not in {None,'stop'}:raise ModelOutputError('model_output_incomplete')
        content=choice['message']['content']
        if not isinstance(content,str):raise ValueError()
        result=json.loads(content)
        if not isinstance(result,dict):raise ValueError()
        return result
    except ModelOutputError:raise
    except (KeyError,IndexError,TypeError,ValueError):raise ModelOutputError('invalid_model_json_response') from None


def chat_json(system,user,max_tokens=1500,*,max_attempts=3):
    from .execution import Execution,Limits,current_execution,consume,ExecutionStopped
    profile=ModelProfile.load()
    if len(system)+len(user)>200000:raise ModelRequestError('model_input_too_large')
    if type(max_tokens) is not int or not 1<=max_tokens<=4000 or not 1<=max_attempts<=3:
        raise ModelRequestError('model_output_or_retry_budget_invalid')
    owned=current_execution.get() is None
    binding=current_execution.set(Execution(Limits(model_calls=max_attempts,retries=max_attempts-1,seconds=90))) if owned else None
    execution=current_execution.get()
    from .observability import context,TraceContext,enabled,span
    import uuid
    trace_binding=context.set(TraceContext(uuid.uuid4().hex)) if enabled() and context.get() is None else None
    try:
        store=CircuitStore()
        for index in range(max_attempts):
            if index:consume('retries')
            consume('model_calls')
            try:ticket=store.admit(profile.identity,profile.timeout)
            except CircuitOpen:
                execution.model_attempts.append(dict(config_id=profile.identity,config_revision=profile.revision,
                    protocol='chat_completions_json',attempt=index+1,wire_started=False,http_status=None,
                    failure='circuit_open',duration_ms=0))
                raise ModelCircuitOpen('model_circuit_open') from None
            started=time.monotonic();failure=None;status=None
            try:
                remaining=execution.limits.seconds-(time.monotonic()-execution.started)
                from .observability import span
                with span('model.request',config_id=profile.identity):
                    result=_once(profile,system,user,max_tokens,min(profile.timeout,max(.001,remaining)))
            except ModelTransportError as error:
                failure=error.kind;status=error.status;store.finish(profile.identity,ticket,False)
                if index+1>=max_attempts:raise
                delay=max(error.retry_after,profile.retry_base*(2**index)+random.uniform(0,profile.retry_base))
                execution.check()
                if delay>=execution.limits.seconds-(time.monotonic()-execution.started):raise ExecutionStopped('deadline_exceeded')
                if execution.cancelled.wait(delay):raise ExecutionStopped('cancelled')
            except ModelOutputError:
                failure='invalid_output';store.finish(profile.identity,ticket,False);raise
            except ModelRequestError:
                failure='request_rejected';store.finish(profile.identity,ticket,True);raise
            except ExecutionStopped:
                failure='execution_stopped';store.abandon(profile.identity,ticket);raise
            except Exception:
                failure='local_error';store.abandon(profile.identity,ticket);raise
            else:
                status=200;store.finish(profile.identity,ticket,True);return result
            finally:
                execution.model_attempts.append(dict(config_id=profile.identity,config_revision=profile.revision,
                    protocol='chat_completions_json',attempt=index+1,http_status=status,failure=failure,
                    wire_started=True,
                    duration_ms=round((time.monotonic()-started)*1000,3)))
    finally:
        if owned:
            cost=execution.snapshot()['cost']
            with span('execution.summary',execution_id=execution.id,model_calls=execution.counts['model_calls'],
                wire_calls=sum(a.get('wire_started',True) for a in execution.model_attempts),
                retries=execution.counts['retries'],cost_status=cost['status'],
                cost_amount=float(cost['amount']) if cost['amount'] is not None else None,currency=cost.get('currency')):pass
        if trace_binding is not None:context.reset(trace_binding)
        if owned:current_execution.reset(binding)
