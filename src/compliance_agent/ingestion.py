"""Durable extraction/review/publish queue. Model output never publishes itself."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from .relational import connect as state_connect, begin_write, require_schema, database_errors
import time
import uuid
import os
from threading import Event, Thread
from .contracts import Clause, PolicyDataset, SourceDocument, SourceLocation, PolicyVersion
from .extraction_review import review_extraction
from .entity_linker import EntityLinker
from .provenance import validate_provenance
from .extraction import extract_markdown_clauses


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def sha(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def draft_document(root: Path, path: Path, version: PolicyVersion, matter: str) -> PolicyDataset:
    root, path = Path(root).resolve(), Path(path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("source_must_be_file_inside_project")
    if path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("source_too_large")
    if not matter.strip():
        raise ValueError("matter_required")
    raw = path.read_bytes()
    relative = path.relative_to(root).as_posix()
    identity = sha([relative, version.id])[:16]
    doc = SourceDocument(id="DOC-UPLOAD-"+identity, name=path.stem, uri=relative,
                         sha256=hashlib.sha256(raw).hexdigest(), synthetic=True)
    extracted = extract_markdown_clauses(path,"CLAUSE-UPLOAD-"+identity)
    if not extracted:
        raise ValueError("source_has_no_clauses")
    clauses = [Clause(id=c.clause_id,version_id=version.id,title=c.title,text=c.text,source_id=doc.id,
                      location=SourceLocation(line_start=c.text_line,line_end=c.text_line_end),
                      applies_to=[matter]) for c in extracted]
    return PolicyDataset(documents=[doc],versions=[version],clauses=clauses)


class IngestionQueue:
    def __init__(self, path: Path, root: Path, *, backend="sqlite"):
        self.path, self.root = Path(path), Path(root).resolve()
        self.backend=backend
        if backend=="postgres":
            require_schema(self.path)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            begin_write(conn)
            conn.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, state TEXT NOT NULL, "
                "snapshot TEXT NOT NULL, result TEXT, approved TEXT, reviewer TEXT, review_digest TEXT, "
                "attempts INTEGER NOT NULL DEFAULT 0, lease TEXT, lease_until REAL, error_type TEXT, published TEXT)")
            conn.execute("CREATE TABLE IF NOT EXISTS events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
                "job_id TEXT NOT NULL, event TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL)")
            conn.execute("CREATE TABLE IF NOT EXISTS attempts (job_id TEXT NOT NULL, attempt INTEGER NOT NULL, "
                         "state TEXT NOT NULL,result TEXT,error_type TEXT,PRIMARY KEY(job_id,attempt))")
            conn.execute('CREATE TABLE IF NOT EXISTS review_changes (job_id TEXT PRIMARY KEY, actor TEXT NOT NULL, reason TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, at TEXT NOT NULL)')
            columns={row['name'] for row in conn.execute('PRAGMA table_info(jobs)')}
            for name,definition in [('managed','INTEGER NOT NULL DEFAULT 0'),('cancel_requested','INTEGER NOT NULL DEFAULT 0'),
                                    ('next_attempt_at','REAL NOT NULL DEFAULT 0'),('cancel_reason','TEXT'),
                                    ('task_kind',"TEXT NOT NULL DEFAULT 'extraction'"),('parent_id','TEXT'),('error_code','TEXT')]:
                if name not in columns:conn.execute(f'ALTER TABLE jobs ADD COLUMN {name} {definition}')
            conn.execute('CREATE INDEX IF NOT EXISTS jobs_parent ON jobs(parent_id)')

    def connect(self):
        return state_connect(self.path,self.backend)

    def event(self, conn, job, action, actor):
        conn.execute("INSERT INTO events(job_id,event,actor,at) VALUES(?,?,?,?)",
                     (job, action, actor, datetime.now(timezone.utc).isoformat()))

    def _prepare_snapshots(self, dataset: PolicyDataset):
        errors = validate_provenance(dataset, self.root)
        if errors:
            raise ValueError("invalid_source: " + "; ".join(errors))
        snapshots = []
        for clause in dataset.clauses:
            document = next(d for d in dataset.documents if d.id == clause.source_id)
            version = next(v for v in dataset.versions if v.id == clause.version_id)
            raw = (self.root/document.uri).read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if digest!=document.sha256:raise ValueError('source_changed_during_registration')
            relative = Path('data/policies/archive')/(digest+'.md')
            self._immutable_file(self.root/relative,raw)
            immutable = document.model_copy(update={'id':document.id+'-'+digest[:16], 'uri':relative.as_posix()})
            linked = clause.model_copy(update={'source_id':immutable.id})
            snapshots.append(PolicyDataset(documents=[immutable], versions=[version], clauses=[linked]).model_dump(mode="json"))
        return snapshots

    @staticmethod
    def _immutable_file(path,raw):
        path.parent.mkdir(parents=True,exist_ok=True)
        temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
        try:
            with temporary.open('xb') as output:
                output.write(raw);output.flush();os.fsync(output.fileno())
            try:os.link(temporary,path)
            except FileExistsError:
                if path.read_bytes()!=raw:raise ValueError('archived_source_corrupted') from None
        finally:
            temporary.unlink(missing_ok=True)

    def _register_prepared(self,conn,snapshots,*,parent_id=None,managed=False):
        jobs=[]
        for snapshot in snapshots:
            job=sha([parent_id,snapshot]) if parent_id else sha(snapshot)
            changed=conn.execute("INSERT INTO jobs(id,state,snapshot,parent_id,managed) VALUES(?,'queued',?,?,?) ON CONFLICT(id) DO NOTHING",
                                 (job,encode(snapshot),parent_id,int(managed))).rowcount
            if changed:self.event(conn,job,'registered','parser-worker' if parent_id else 'operator')
            from .observability import capture_task
            if changed:capture_task(conn,'ingestion',job)
            jobs.append(job)
        return jobs

    def register(self,dataset:PolicyDataset):
        snapshots=self._prepare_snapshots(dataset)
        with self.connect() as conn:
            return self._register_prepared(conn,snapshots)

    def register_file(self,filename,raw,version,matter,allowed_roles,actor,*,extract_after_parse=True):
        # Persist bytes and a typed request, deliberately without calling a parser.
        from .document_intake import MAX_BYTES,PARSER_VERSION,DocumentError
        filename=Path(filename.replace('\\','/')).name
        suffix=Path(filename).suffix.lower()
        if not raw or len(raw)>MAX_BYTES:raise DocumentError('empty_or_oversize_file')
        if suffix not in {'.md','.txt','.pdf','.docx'}:raise DocumentError('unsupported_file_format')
        if not matter.strip() or not allowed_roles or set(allowed_roles)-{'employee','compliance'}:
            raise ValueError('invalid_file_business_metadata')
        version=PolicyVersion.model_validate(version)
        digest=hashlib.sha256(raw).hexdigest()
        path=self.root/'data/policies/uploads'/(digest+'.queued'+suffix)
        self._immutable_file(path,raw)
        snapshot=dict(task_kind='file_parse',schema_version=1,parser_version=PARSER_VERSION,
            filename=filename,original_uri=path.relative_to(self.root).as_posix(),original_sha256=digest,
            version=version.model_dump(mode='json'),matter=matter,allowed_roles=sorted(set(allowed_roles)),
            extract_after_parse=bool(extract_after_parse))
        job=sha(snapshot)
        with self.connect() as conn:
            changed=conn.execute("INSERT INTO jobs(id,state,snapshot,task_kind,managed) VALUES(?,'queued',?,'file_parse',1) ON CONFLICT(id) DO NOTHING",
                                 (job,encode(snapshot))).rowcount
            if changed:self.event(conn,job,'file_queued',actor)
            from .observability import capture_task
            if changed:capture_task(conn,'ingestion',job)
        return self.get(job)

    def file_source(self,snapshot):
        path=(self.root/snapshot['original_uri']).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():raise ValueError('queued_file_source_missing')
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=snapshot['original_sha256']:raise ValueError('queued_file_source_changed')
        return path,raw

    def _parse_file(self,snapshot):
        from .document_intake import PARSER_VERSION,store_file
        if snapshot['parser_version']!=PARSER_VERSION:raise ValueError('queued_parser_version_changed')
        _,raw=self.file_source(snapshot)
        data,metadata=store_file(self.root,snapshot['filename'],raw,PolicyVersion.model_validate(snapshot['version']),snapshot['matter'])
        data=data.model_copy(update={'clauses':[c.model_copy(update={'allowed_roles':snapshot['allowed_roles']}) for c in data.clauses]})
        return self._prepare_snapshots(data),dict(phase='parsed',warnings=metadata['warnings'],parser_version=PARSER_VERSION,
              original_sha256=snapshot['original_sha256'],blocks=len(data.clauses))

    def get(self, job):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
        if row is None:
            raise KeyError("unknown_job")
        item = dict(row)
        for field in ("snapshot", "result", "approved", "published"):
            if item[field] is not None:
                item[field] = json.loads(item[field])
        return item

    def list_jobs(self):
        with self.connect() as conn:
            return [dict(r) for r in conn.execute("SELECT id,state,attempts,error_type,error_code,reviewer,task_kind,parent_id,managed FROM jobs ORDER BY "+("position" if self.backend=="postgres" else "rowid"))]

    def history(self, job):
        self.get(job)
        with self.connect() as conn:
            events=[dict(row) for row in conn.execute(
                "SELECT sequence,event,actor,at FROM events WHERE job_id=? ORDER BY sequence",(job,))]
            attempts=[dict(row) for row in conn.execute(
                "SELECT attempt,state,error_type FROM attempts WHERE job_id=? ORDER BY attempt",(job,))]
            changes=[dict(row) for row in conn.execute('SELECT actor,reason,before_json,after_json,at FROM review_changes WHERE job_id=?',(job,))]
        return {'events':events,'attempts':attempts,'review_changes':changes}

    def _claim(self, retry_failed, seen, job_id=None, lease_seconds=180, managed_only=False,task_kinds=None):
        with self.connect() as conn:
            begin_write(conn)
            now = time.time()
            lease_scope=' AND id=?' if job_id is not None else ''
            if managed_only:lease_scope+=' AND managed=1'
            lease_params=(now,job_id) if job_id is not None else (now,)
            expired=list(conn.execute("SELECT id,attempts,cancel_requested FROM jobs WHERE state='extracting' AND lease_until < ?"+lease_scope,lease_params))
            for expired_job in expired:
                state='cancelled' if expired_job['cancel_requested'] else 'failed'
                conn.execute('UPDATE attempts SET state=?,error_type=? WHERE job_id=? AND attempt=?',
                    (state,'ExpiredLease',expired_job['id'],expired_job['attempts']))
                self.event(conn,expired_job['id'],'lease_expired','queue-monitor')
            # An expired lease is recoverable; an observation timeout alone is not.
            conn.execute("UPDATE jobs SET state=CASE WHEN cancel_requested=1 THEN 'cancelled' WHEN managed=1 AND attempts<3 THEN 'queued' ELSE 'failed' END,error_type='ExpiredLease',lease=NULL,lease_until=NULL "
                         "WHERE state='extracting' AND lease_until < ?"+lease_scope, lease_params)
            conn.execute("UPDATE jobs SET state='publish_failed',error_type='ExpiredLease',lease=NULL,lease_until=NULL "
                         "WHERE state='publishing' AND lease_until < ?"+lease_scope, lease_params)
            states = "('queued','failed')" if retry_failed else "('queued')"
            excluded = " AND id NOT IN (" + ",".join("?" for _ in seen) + ")" if seen else ""
            targeted=' AND id=?' if job_id is not None else ''
            managed=' AND managed=1' if managed_only else ''
            kinds=' AND task_kind IN ('+','.join('?' for _ in task_kinds)+')' if task_kinds else ''
            params=(now,)+tuple(seen)+((job_id,) if job_id is not None else ())+tuple(task_kinds or ())
            order='position' if self.backend=='postgres' else 'rowid'
            row = conn.execute(f"SELECT * FROM jobs WHERE state IN {states} AND attempts < 3 AND cancel_requested=0 AND next_attempt_at<=? {excluded} {targeted} {managed} {kinds} ORDER BY {order} LIMIT 1",params).fetchone()
            if row is None:
                return None
            token = uuid.uuid4().hex
            conn.execute("UPDATE jobs SET state='extracting',attempts=attempts+1,lease=?,lease_until=?,error_type=NULL,error_code=NULL WHERE id=?",
                         (token, now + lease_seconds, row['id']))
            conn.execute('INSERT INTO attempts(job_id,attempt,state) VALUES(?,?,?)',
                         (row['id'],row['attempts']+1,'extracting'))
            self.event(conn, row['id'], "parsing" if row['task_kind']=='file_parse' else "extracting", "worker")
            return row['id'], token

    def heartbeat(self,job,token,lease_seconds=180):
        now=time.time()
        with self.connect() as conn:
            return conn.execute("UPDATE jobs SET lease_until=? WHERE id=? AND state='extracting' AND lease=? AND lease_until>? AND cancel_requested=0",
                (now+lease_seconds,job,token,now)).rowcount==1

    def dispatch(self,job,actor):
        with self.connect() as conn:
            changed=conn.execute("UPDATE jobs SET managed=1 WHERE id=? AND state='queued' AND cancel_requested=0",(job,)).rowcount
            if not changed:raise ValueError('job_not_dispatchable')
            self.event(conn,job,'dispatched',actor)
        return self.get(job)

    def cancel(self,job,actor,reason):
        if not reason.strip():raise ValueError('cancel_reason_required')
        with self.connect() as conn:
            changed=conn.execute("UPDATE jobs SET cancel_requested=1,cancel_reason=?,state=CASE WHEN state='extracting' THEN 'extracting' ELSE 'cancelled' END "
                                 "WHERE id=? AND state IN ('queued','failed','extracting')",(reason.strip(),job)).rowcount
            if not changed:raise ValueError('job_not_cancellable')
            self.event(conn,job,'cancel_requested',actor)
        return self.get(job)

    @staticmethod
    def candidate(snapshot, result):
        original = Clause.model_validate(snapshot['clauses'][0])
        fields = dict(approval_roles=[], approval_steps=[], required_materials=[], preconditions=[], risks=[], exceptions=[], exception_rules=[], amount_condition=None)
        names = {"role":"approval_roles", "material":"required_materials", "risk":"risks", "exception":"exceptions", "precondition":"preconditions"}
        for fact in result['payload']['facts']:
            if fact['kind'] in names:
                values = fields[names[fact['kind']]]
                if fact['value'] not in values:
                    values.append(fact['value'])
            elif fact['kind'] == 'threshold':
                condition = EntityLinker.amount(fact['quote'])
                if condition is None:
                    raise ValueError("unparsed_threshold_requires_manual_correction")
                if fields['amount_condition'] is not None and fields['amount_condition'] != condition:
                    raise ValueError("multiple_thresholds_require_manual_correction")
                fields['amount_condition'] = condition
        fields['approval_steps'] = [dict(order=i, role=role) for i,role in enumerate(fields['approval_roles'],1)]
        structured=result['payload'].get('fields') or {}
        if structured.get('approval_steps'):
            fields['approval_steps']=[{'order':s['order'],'role':s['role']} for s in structured['approval_steps']]
            fields['approval_roles']=[s['role'] for s in fields['approval_steps']]
        if structured.get('amount_condition'):
            amount=structured['amount_condition']
            fields['amount_condition']={key:amount[key] for key in ['operator','value']}
            fields['amount_condition']['currency']=amount.get('currency','CNY')
        for key in ['applicable_departments','applicable_business_roles','dependencies']:
            if key in structured: fields[key]=list(dict.fromkeys(item['value'] for item in structured[key]))
        if structured.get('exceptions'):
            fields['exceptions']=list(dict.fromkeys(fields['exceptions']+[item['value'] for item in structured['exceptions']]))
        return Clause.model_validate(original.model_dump() | fields)

    def process(self, extractor, limit=20, retry_failed=False, job_id=None, *, lease_seconds=180,heartbeat_interval=5,
                managed_only=False,auto_retry=False,task_kinds=None):
        if not 1 <= limit <= 100:
            raise ValueError("batch_limit_out_of_range")
        if not .2<=lease_seconds<=3600 or not .01<=heartbeat_interval<lease_seconds:
            raise ValueError('invalid_worker_lease_configuration')
        if task_kinds is not None and (not task_kinds or set(task_kinds)-{'extraction','file_parse'}):
            raise ValueError('invalid_task_kind_filter')
        output = []
        seen = set()
        for _ in range(limit):
            claim = self._claim(retry_failed, seen,job_id,lease_seconds,managed_only,task_kinds)
            if claim is None:
                break
            job, token = claim
            seen.add(job)
            item = self.get(job)
            from .observability import task_span
            with task_span('ingestion',job,job_id=job,task_kind=item['task_kind']) as trace_data:
                original = item['snapshot']['clauses'][0] if item['task_kind']=='extraction' else None
                stopping=Event()
                def renew(identity=job,owner=token,signal=stopping):
                    while not signal.wait(heartbeat_interval):
                        try:
                            if not self.heartbeat(identity,owner,lease_seconds):break
                        except database_errors():
                            break  # Completion fence refuses a lost/expired lease.
                renewer=Thread(target=renew,daemon=True);renewer.start()
                next_attempt=0;prepared=None;error_code=None
                try:
                    if item['task_kind']=='file_parse':
                        prepared,result=self._parse_file(item['snapshot'])
                        state,error='parsed',None
                    else:
                        dataset = PolicyDataset.model_validate(item['snapshot'])
                        if validate_provenance(dataset, self.root):
                            raise ValueError("source_changed_since_registration")
                        external = extractor(original['text'])
                        result = review_extraction(original['text'], external.get('payload', external))
                        if result['status'] == 'pending_review':
                            result['candidate'] = self.candidate(item['snapshot'], result).model_dump(mode='json')
                            proposed=(result['payload'].get('fields') or {}).get('effective_from')
                            result['proposed_effective_from']=proposed['value'] if proposed else None
                            result['review_warnings']=['引用和字段字面校验不等于语义审核通过；请核对角色、条件、顺序及例外。']
                            if proposed and proposed['value']!=item['snapshot']['versions'][0]['effective_from']:
                                result['review_warnings'].append('抽取生效日期与登记版本不一致；请核对后以正确版本重新登记。')
                        state, error = result['status'], None
                except Exception as exc:
                    result, state, error = None, 'failed', type(exc).__name__
                    from .document_intake import DocumentError
                    if isinstance(exc,DocumentError):error_code=exc.code
                    if auto_retry and error in {'ModelTransportError','ModelCircuitOpen','TimeoutError','ConnectionError','ServiceUnavailable','SessionExpired'} and item['attempts']<3:
                        state='queued';next_attempt=time.time()+(15 if error=='ModelCircuitOpen' else min(2**item['attempts'],30))
                finally:
                    stopping.set();renewer.join(timeout=min(heartbeat_interval+1,11))
                with self.connect() as conn:
                    begin_write(conn)
                    current=conn.execute('SELECT state,lease,lease_until,cancel_requested FROM jobs WHERE id=?',(job,)).fetchone()
                    if current['state']=='cancelled' and current['cancel_requested']:
                        output.append(dict(id=job,state='cancelled',error_type='Cancelled'))
                        continue
                    if current['state']!='extracting' or current['lease']!=token:
                        raise RuntimeError('worker_lease_lost')
                    if current['cancel_requested']:
                        result,state,error,next_attempt,prepared,error_code=None,'cancelled','Cancelled',0,None,None
                    elif current['lease_until']<time.time():
                        raise RuntimeError('worker_lease_expired')
                    if prepared is not None and state=='parsed':
                        # Child registration, parent receipt and attempt event are one
                        # transaction. Lost acknowledgement can only return that receipt.
                        result['child_jobs']=self._register_prepared(conn,prepared,parent_id=job,
                            managed=item['snapshot']['extract_after_parse'])
                    count = conn.execute("UPDATE jobs SET state=?,result=?,error_type=?,error_code=?,lease=NULL,lease_until=NULL,next_attempt_at=? "
                        "WHERE id=? AND state='extracting' AND lease=?",(state,encode(result) if result else None,error,error_code,next_attempt,job,token)).rowcount
                    if count != 1:
                        raise RuntimeError("worker_lease_lost")
                    attempt = conn.execute("SELECT attempts FROM jobs WHERE id=?", (job,)).fetchone()[0]
                    conn.execute("UPDATE attempts SET state=?,result=?,error_type=? WHERE job_id=? AND attempt=?",
                                 (state,encode(result) if result else None,error,job,attempt))
                    self.event(conn, job, state, "worker")
                trace_data['status']=state
                output.append(dict(id=job,state=state,error_type=error))
        return output

    def replay(self, job, attempt=None):
        item = self.get(job)
        if attempt is not None:
            with self.connect() as conn:
                row = conn.execute("SELECT result FROM attempts WHERE job_id=? AND attempt=?",(job,attempt)).fetchone()
            if row is None:
                raise KeyError("unknown_attempt")
            item['result'] = json.loads(row[0]) if row[0] else None
        if not item['result']:
            raise ValueError("no_model_result_to_replay")
        if item['task_kind']=='file_parse':
            self.file_source(item['snapshot'])
            return {'status':'parsed','source_sha256':item['snapshot']['original_sha256'],
                    'child_jobs':item['result']['child_jobs'],'replay':'verified_existing_receipt_no_parser_or_model_call'}
        original = item['snapshot']['clauses'][0]['text']
        return review_extraction(original, item['result']['payload'])

    def retry(self, job, reviewer):
        if not reviewer.strip():
            raise ValueError("reviewer_required")
        with self.connect() as conn:
            changed = conn.execute("UPDATE jobs SET state='queued',error_type=NULL,error_code=NULL,cancel_requested=0,cancel_reason=NULL,next_attempt_at=0 WHERE id=? "
                                   "AND state IN ('failed','rejected','cancelled') AND attempts < 3",(job,)).rowcount
            if changed != 1:
                raise ValueError("job_not_retryable_or_attempt_budget_exhausted")
            self.event(conn,job,'retry_requested',reviewer)

    def approve(self, job, reviewed: Clause, reviewer: str, reason: str = ''):
        if not reviewer.strip():
            raise ValueError("reviewer_required")
        item = self.get(job)
        if item['state'] != 'pending_review':
            raise ValueError("job_not_pending_review")
        if self.replay(job)['status'] != 'pending_review':
            raise ValueError("extraction_failed_grounding")
        proposed=(item.get('result') or {}).get('proposed_effective_from')
        if proposed and proposed!=item['snapshot']['versions'][0]['effective_from']:
            raise ValueError('effective_date_mismatch_requires_new_intake')
        before=(item.get('result') or {}).get('candidate')
        corrected=before is not None and Clause.model_validate(before)!=reviewed
        original = Clause.model_validate(item['snapshot']['clauses'][0]).model_dump(mode='json')
        for key in ('id','version_id','source_id','text','location','applies_to','allowed_roles'):
            if reviewed.model_dump(mode='json')[key] != original[key]:
                raise ValueError("review_cannot_change_source_or_access_metadata")
        for key in ('applicable_departments','applicable_business_roles','exception_rules','amount_condition'):
            if original.get(key) and reviewed.model_dump(mode='json')[key]!=original[key]:
                raise ValueError('review_cannot_drop_known_applicability_constraints')
        candidate = PolicyDataset.model_validate(item['snapshot'] | {'clauses':[reviewed.model_dump(mode='json')]})
        errors = validate_provenance(candidate, self.root)
        if errors:
            raise ValueError("review_not_grounded: " + "; ".join(errors))
        if corrected and not reason.strip():
            raise ValueError('review_correction_reason_required')
        approved = candidate.model_dump(mode='json')
        with self.connect() as conn:
            changed = conn.execute("UPDATE jobs SET state='approved',approved=?,reviewer=?,review_digest=? WHERE id=? AND state='pending_review'",
                (encode(approved),reviewer,sha(approved),job)).rowcount
            if changed != 1:
                raise ValueError("concurrent_review")
            self.event(conn,job,'approved',reviewer)
            if corrected:
                conn.execute('INSERT INTO review_changes VALUES(?,?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET actor=excluded.actor,reason=excluded.reason,before_json=excluded.before_json,after_json=excluded.after_json,at=excluded.at',
                    (job,reviewer,reason.strip(),encode(before),reviewed.model_dump_json(),datetime.now(timezone.utc).isoformat()))
        return self.get(job)

    def reject(self, job, reviewer):
        if not reviewer.strip():
            raise ValueError("reviewer_required")
        with self.connect() as conn:
            if conn.execute("UPDATE jobs SET state='rejected',reviewer=? WHERE id=? AND state='pending_review'",(reviewer,job)).rowcount != 1:
                raise ValueError("job_not_pending_review")
            self.event(conn,job,'rejected',reviewer)

    def record_governed_publication(self, job, receipt, expected_digest, actor):
        if receipt.get('status') != 'committed' or receipt.get('approved_digest') != expected_digest:
            raise ValueError('invalid_governed_receipt')
        with self.connect() as conn:
            begin_write(conn)
            row = conn.execute('SELECT state,review_digest FROM jobs WHERE id=?', (job,)).fetchone()
            if row is None or row['review_digest'] != expected_digest:
                raise ValueError('governed_job_snapshot_changed')
            if row['state'] == 'published':
                return receipt
            if row['state'] not in {'approved', 'publish_failed'}:
                raise ValueError('governed_job_not_ready')
            conn.execute("UPDATE jobs SET state='published',published=?,error_type=NULL,lease=NULL,lease_until=NULL WHERE id=?",
                         (encode(receipt), job))
            self.event(conn, job, 'governed_published', actor)
        return receipt

    def publish(self, job, publisher):
        item = self.get(job)
        if item['state'] == 'published':
            return item['published']
        if item['state'] not in ('approved','publish_failed') or not item['reviewer']:
            raise ValueError("human_approval_required")
        if sha(item['approved']) != item['review_digest']:
            raise ValueError("approved_snapshot_modified")
        dataset = PolicyDataset.model_validate(item['approved'])
        if validate_provenance(dataset,self.root):
            raise ValueError("source_changed_after_review")
        token = uuid.uuid4().hex
        with self.connect() as conn:
            if conn.execute("UPDATE jobs SET state='publishing',lease=?,lease_until=? WHERE id=? AND state IN ('approved','publish_failed')",
                            (token,time.time()+180,job)).rowcount != 1:
                raise ValueError("publication_already_running")
            self.event(conn,job,'publishing',item['reviewer'])
        try:
            receipt = publisher(dataset)
            if receipt.get('status') != 'committed':
                raise ValueError("publisher_did_not_commit")
        except Exception as exc:
            with self.connect() as conn:
                conn.execute("UPDATE jobs SET state='publish_failed',error_type=?,lease=NULL,lease_until=NULL WHERE id=? AND lease=?",(type(exc).__name__,job,token))
                self.event(conn,job,'publish_failed','publisher')
            raise
        with self.connect() as conn:
            if conn.execute("UPDATE jobs SET state='published',published=?,error_type=NULL,lease=NULL,lease_until=NULL WHERE id=? AND lease=?",
                            (encode(receipt),job,token)).rowcount != 1:
                raise RuntimeError("publication_lease_lost")
            self.event(conn,job,'published',item['reviewer'])
        return receipt
