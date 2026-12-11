"""Immutable formal knowledge facts and atomic, recoverable projection outbox."""
from datetime import date,datetime,timezone
import hashlib
import json
from pathlib import Path
import time
import uuid
from .contracts import PolicyDataset
from .graph_store import ComplianceGraph
from .governance import clause_digest
from .provenance import validate_provenance
from .relational import connect,begin_write,runtime_backend


def canonical(dataset):
    data=dataset.model_dump(mode='json')
    for key in ['documents','versions','clauses']:data[key]=sorted(data[key],key=lambda row:row['id'])
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def checksum(text):return hashlib.sha256(text.encode()).hexdigest()


class ProjectionUnavailable(RuntimeError):pass


def managed_mode():
    import os
    mode=os.getenv('COMPLIANCE_KNOWLEDGE_MODE','legacy')
    if mode not in {'legacy','managed'}:raise ValueError('invalid_knowledge_mode')
    if mode=='managed' and runtime_backend()!='postgres':raise ValueError('managed_knowledge_requires_postgres')
    return mode=='managed'


def runtime_store():
    import os
    from .settings import ROOT
    return KnowledgeStore(Path(os.getenv('COMPLIANCE_GOVERNANCE_DB',str(ROOT/'data/runtime/governance.sqlite3'))),backend=runtime_backend())


def install_schema(path=None,backend='postgres'):
    with connect(path,backend) as conn:
        begin_write(conn)
        for statement in (Path(__file__).parent/'migrations/002_knowledge.sql').read_text().split(';'):
            if statement.strip():conn.execute(statement)
        if backend=='postgres':conn.execute('UPDATE state_schema SET version=2 WHERE id=1 AND version=1')


class KnowledgeStore:
    def __init__(self,path,*,backend='sqlite'):
        self.path=path;self.backend=backend
        if backend=='sqlite':install_schema(path,backend)

    def connect(self):return connect(self.path,self.backend)

    @staticmethod
    def event(conn,revision,event,actor):
        conn.execute('INSERT INTO knowledge_events VALUES(?,?,?,?,?)',
                     (uuid.uuid4().hex,revision,event,actor,datetime.now(timezone.utc).isoformat()))

    def _snapshot(self,conn,revision):
        row=conn.execute('SELECT * FROM knowledge_snapshots WHERE revision=?',(revision,)).fetchone()
        if row is None or checksum(row['dataset'])!=row['digest']:raise ProjectionUnavailable('knowledge_snapshot_integrity_failed')
        return dict(row)|{'parsed':PolicyDataset.model_validate_json(row['dataset'])}

    def current(self):
        with self.connect() as conn:
            head=conn.execute('SELECT * FROM knowledge_head WHERE id=1').fetchone()
            if head is None:raise ProjectionUnavailable('knowledge_bootstrap_required')
            return self._snapshot(conn,head['revision'])|{'projected_revision':head['projected_revision']}

    def bootstrap(self,dataset,actor='offline-migration'):
        if len(dataset.clauses)>500 or len(dataset.documents)>1000 or len(dataset.versions)>1000:
            raise ValueError('formal_snapshot_budget_exceeded')
        text=canonical(dataset)
        with self.connect() as conn:
            begin_write(conn)
            head=conn.execute('SELECT revision FROM knowledge_head WHERE id=1').fetchone()
            if head:
                prior=self._snapshot(conn,head[0])
                if prior['digest']!=checksum(text):raise ValueError('bootstrap_already_exists_no_overwrite')
                return head[0]
            conn.execute('INSERT INTO knowledge_head VALUES(1,1,0)')
            self._insert_snapshot(conn,1,text,'bootstrap',None,actor,'已有图谱一次性离线快照迁移')
            return 1

    def _insert_snapshot(self,conn,revision,text,kind,release_id,actor,reason):
        conn.execute('INSERT INTO knowledge_snapshots VALUES(?,?,?,?,?,?,?,?)',
            (revision,text,checksum(text),kind,release_id,actor,reason,datetime.now(timezone.utc).isoformat()))
        conn.execute("INSERT INTO knowledge_outbox(revision,state) VALUES(?,'pending')",(revision,))
        from .observability import capture_task
        capture_task(conn,'projection',str(revision))
        self.event(conn,revision,kind,actor)

    def lookup_receipt(self,identity):
        with self.connect() as conn:
            row=conn.execute('SELECT receipt FROM knowledge_releases WHERE id=?',(identity,)).fetchone()
            return json.loads(row[0]) if row else None

    def commit_release(self,package,lease,actor,root,*,fault_before_outbox=False):
        from .observability import task_span,span
        with task_span('ingestion',package['payload']['job_id'],job_id=package['payload']['job_id']):
            with span('knowledge.publish'):
                return self._commit_release(package,lease,actor,root,fault_before_outbox=fault_before_outbox)

    def _commit_release(self,package,lease,actor,root,*,fault_before_outbox=False):
        payload=package['payload'];proposal=PolicyDataset.model_validate(payload['proposal'])
        if validate_provenance(proposal,root):raise ValueError('publication_source_changed')
        with self.connect() as conn:
            begin_write(conn)
            prior=conn.execute('SELECT receipt FROM knowledge_releases WHERE id=?',(package['id'],)).fetchone()
            if prior:return json.loads(prior[0])
            from .governance import digest
            saved=conn.execute('SELECT payload FROM publication_packages WHERE id=?',(package['id'],)).fetchone()
            if saved is None or json.loads(saved[0])!=payload or digest(payload)!=package['id']:
                raise ValueError('immutable_review_package_mismatch')
            workflow=conn.execute('SELECT * FROM publication_workflows WHERE id=?',(package['id'],)).fetchone()
            if (workflow is None or workflow['state']!='publishing' or workflow['lease']!=lease
                    or not workflow['lease_until'] or workflow['lease_until']<=time.time()):
                raise ValueError('publication_owner_lease_changed')
            approvals=json.loads(workflow['approvals'])
            if len({item['subject'] for item in approvals})!=2 or actor not in {item['subject'] for item in approvals}:
                raise ValueError('two_independent_confirmers_required')
            if payload['reviewer'] in {item['subject'] for item in approvals}:raise ValueError('content_reviewer_cannot_confirm')
            job=conn.execute('SELECT state,review_digest,reviewer,approved FROM jobs WHERE id=?',(payload['job_id'],)).fetchone()
            if (job is None or job['state'] not in {'approved','publish_failed'} or job['review_digest']!=payload['approved_digest']
                    or job['reviewer']!=payload['reviewer'] or not payload['complete']
                    or json.loads(job['approved'])!=payload['proposal'] or workflow['job_id']!=payload['job_id']):raise ValueError('approved_snapshot_changed')
            head=conn.execute('SELECT revision FROM knowledge_head WHERE id=1').fetchone()[0]
            current=self._snapshot(conn,head)['parsed']
            graph=ComplianceGraph(current,date.fromisoformat(payload['as_of']),'admin')
            if {c.id:clause_digest(c) for c in graph.active_clauses()}!=payload['catalogue_fingerprints']:
                raise ValueError('formal_catalogue_changed_rebuild_required')
            merged={}
            for key in ['documents','versions','clauses']:
                rows={row.id:row for row in getattr(current,key)}
                rows.update({row.id:row for row in getattr(proposal,key)})
                merged[key]=list(rows.values())
            dataset=PolicyDataset(**merged);revision=head+1;text=canonical(dataset)
            if len(dataset.clauses)>500:raise ValueError('formal_snapshot_budget_exceeded')
            receipt=dict(status='committed',publication_id=package['id'],approved_digest=payload['approved_digest'],
                revision=revision,snapshot_digest=checksum(text),commit_store='relational_fact',
                documents=len(proposal.documents),versions=len(proposal.versions),clauses=len(proposal.clauses))
            conn.execute('INSERT INTO knowledge_releases(id,revision,receipt,package) VALUES(?,?,?,?)',
                         (package['id'],revision,json.dumps(receipt),json.dumps(package,ensure_ascii=False)))
            if fault_before_outbox:raise RuntimeError('injected_before_outbox')
            self._insert_snapshot(conn,revision,text,'published',package['id'],actor,'双人确认的正式发布事实')
            conn.execute('UPDATE knowledge_head SET revision=? WHERE id=1',(revision,))
            return receipt

    def withdraw_latest(self,identity,actor,expected_revision,reason):
        if len(reason.strip())<5:raise ValueError('withdrawal_reason_required')
        with self.connect() as conn:
            begin_write(conn)
            row=conn.execute('SELECT * FROM knowledge_releases WHERE id=?',(identity,)).fetchone()
            if row is None:raise KeyError('formal_release_not_found')
            creator=conn.execute('SELECT creator FROM publication_workflows WHERE id=?',(identity,)).fetchone()
            if creator is None or creator[0]!=actor:raise ValueError('release_creator_required')
            if row['withdrawn_revision']:return {'revision':row['withdrawn_revision'],'state':'withdrawn'}
            head=conn.execute('SELECT revision FROM knowledge_head WHERE id=1').fetchone()[0]
            if head!=expected_revision or head!=row['revision']:raise ValueError('only_latest_release_can_be_withdrawn')
            previous=self._snapshot(conn,head-1);revision=head+1
            self._insert_snapshot(conn,revision,previous['dataset'],'withdrawn',identity,actor,reason.strip())
            conn.execute('UPDATE knowledge_head SET revision=? WHERE id=1',(revision,))
            conn.execute('UPDATE knowledge_releases SET withdrawn_revision=? WHERE id=?',(revision,identity))
            return {'revision':revision,'state':'withdrawn'}

    def status(self):
        current=self.current()
        with self.connect() as conn:
            tasks=[dict(row) for row in conn.execute('SELECT revision,state,attempts,error_type,force_rebuild FROM knowledge_outbox ORDER BY revision DESC LIMIT 30')]
        return dict(revision=current['revision'],projected_revision=current['projected_revision'],digest=current['digest'],
                    projection_ready=current['revision']==current['projected_revision'],tasks=tasks)

    def claim(self,lease_seconds=180):
        now=time.time();lease=uuid.uuid4().hex
        with self.connect() as conn:
            begin_write(conn)
            conn.execute("UPDATE knowledge_outbox SET state='pending',lease=NULL,lease_until=NULL,error_type='ExpiredLease' WHERE state='running' AND lease_until<?",(now,))
            head=conn.execute('SELECT revision FROM knowledge_head WHERE id=1').fetchone()[0]
            conn.execute("UPDATE knowledge_outbox SET state='superseded' WHERE revision<? AND state IN ('pending','failed')",(head,))
            row=conn.execute("SELECT * FROM knowledge_outbox WHERE revision=? AND state IN ('pending','failed') AND attempts<3",(head,)).fetchone()
            if row is None:return None
            conn.execute("UPDATE knowledge_outbox SET state='running',attempts=attempts+1,lease=?,lease_until=? WHERE revision=?",(lease,now+lease_seconds,head))
            return self._snapshot(conn,head)|{'lease':lease,'force_rebuild':bool(row['force_rebuild'])}

    def renew(self,revision,lease,lease_seconds=180):
        with self.connect() as conn:
            return conn.execute("UPDATE knowledge_outbox SET lease_until=? WHERE revision=? AND lease=? AND state='running' AND lease_until>?",
                (time.time()+lease_seconds,revision,lease,time.time())).rowcount==1

    def complete(self,revision,lease,error_type=None):
        with self.connect() as conn:
            begin_write(conn)
            head=conn.execute('SELECT revision FROM knowledge_head WHERE id=1').fetchone()[0]
            state='superseded' if head!=revision else ('failed' if error_type else 'done')
            changed=conn.execute('UPDATE knowledge_outbox SET state=?,error_type=?,lease=NULL,lease_until=NULL WHERE revision=? AND lease=? AND state=\'running\' AND lease_until>?',
                (state,error_type,revision,lease,time.time())).rowcount
            if changed!=1:raise ValueError('projection_owner_lease_changed')
            if state=='done':conn.execute('UPDATE knowledge_head SET projected_revision=? WHERE id=1 AND revision=?',(revision,revision))
            self.event(conn,revision,'projection_'+state,'projection-worker')

    def rebuild(self,actor):
        with self.connect() as conn:
            begin_write(conn)
            head=conn.execute('SELECT revision FROM knowledge_head WHERE id=1').fetchone()[0]
            row=conn.execute('SELECT state,lease_until FROM knowledge_outbox WHERE revision=?',(head,)).fetchone()
            if row['state']=='running' and row['lease_until']>time.time():raise ValueError('projection_running')
            conn.execute("UPDATE knowledge_outbox SET state='pending',attempts=0,lease=NULL,lease_until=NULL,error_type=NULL,force_rebuild=1 WHERE revision=?",(head,))
            conn.execute('UPDATE knowledge_head SET projected_revision=0 WHERE id=1')
            self.event(conn,head,'rebuild_requested',actor)
        return self.status()
