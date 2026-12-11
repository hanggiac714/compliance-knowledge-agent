"""Durable two-person release approvals and hashed recovery capabilities.

SQLite governs human steps; the graph publisher must provide its own transactional
snapshot check and idempotency receipt to bridge a crash after graph commit.
"""
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import sqlite3
from .relational import connect as state_connect, begin_write, require_schema, database_errors
import time
from .contracts import Contract
from pydantic import Field, field_validator


class ConfirmationRequest(Contract):
    expected_revision: int = Field(ge=0)
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator('reason')
    @classmethod
    def meaningful(cls, value):
        if len(value.strip()) < 5:
            raise ValueError('reason_too_short')
        return value.strip()


class ResumeRequest(Contract):
    recovery_token: str = Field(min_length=20, max_length=200)


class PublicationWorkflow:
    def __init__(self, path, *, backend="sqlite"):
        self.path = Path(path)
        self.backend=backend
        if backend=="postgres":
            require_schema(self.path)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('CREATE TABLE IF NOT EXISTS publication_workflows ('
                         'id TEXT PRIMARY KEY,job_id TEXT NOT NULL,creator TEXT NOT NULL,'
                         'state TEXT NOT NULL,revision INTEGER NOT NULL,token_hash TEXT NOT NULL,'
                         'approvals TEXT NOT NULL,lease TEXT,lease_until REAL,receipt TEXT,error_type TEXT)')
            conn.execute('CREATE TABLE IF NOT EXISTS publication_workflow_events ('
                         'seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT NOT NULL,actor TEXT NOT NULL,'
                         'event TEXT NOT NULL,reason TEXT,at TEXT NOT NULL)')

    def connect(self):
        return state_connect(self.path,self.backend)

    @staticmethod
    def event(conn, identity, actor, event, reason=None):
        conn.execute('INSERT INTO publication_workflow_events (id,actor,event,reason,at) VALUES (?,?,?,?,?)',
                     (identity, actor, event, reason, datetime.now(timezone.utc).isoformat()))

    def create(self, package, actor):
        if not package['payload']['complete']:
            raise ValueError('incomplete_package_cannot_be_approved')
        token = secrets.token_urlsafe(32)
        with self.connect() as conn:
            begin_write(conn)
            # One active release per job; callers must explicitly withdraw an old
            # package rather than accidentally approving multiple snapshots.
            prior = conn.execute("SELECT id FROM publication_workflows WHERE job_id=? AND state <> 'withdrawn'",
                                 (package['payload']['job_id'],)).fetchone()
            if prior:
                if prior['id'] != package['id']:
                    raise ValueError('withdraw_previous_workflow_before_rebuild')
                return {'workflow': self.get(package['id']), 'recovery_token': None}
            if conn.execute('SELECT 1 FROM publication_workflows WHERE id=?', (package['id'],)).fetchone():
                raise ValueError('withdrawn_package_cannot_be_reused')
            conn.execute('INSERT INTO publication_workflows VALUES (?,?,?, ?,0,?, ?,NULL,NULL,NULL,NULL)',
                         (package['id'], package['payload']['job_id'], actor, 'awaiting_confirmations',
                          hashlib.sha256(token.encode()).hexdigest(), '[]'))
            self.event(conn, package['id'], actor, 'created')
        return {'workflow': self.get(package['id']), 'recovery_token': token}

    def get(self, identity):
        with self.connect() as conn:
            row = conn.execute('SELECT * FROM publication_workflows WHERE id=?', (identity,)).fetchone()
            if row is None:
                raise KeyError('workflow_not_found')
            result = dict(row)
            result.pop('token_hash')
            result.pop('lease')
            result['approvals'] = json.loads(result['approvals'])
            result['receipt'] = json.loads(result['receipt']) if result['receipt'] else None
            result['events'] = [dict(x) for x in conn.execute(
                'SELECT actor,event,reason,at FROM publication_workflow_events WHERE id=? ORDER BY seq', (identity,))]
            return result

    def confirm(self, package, actor, request):
        identity = package['id']
        if actor == package['payload']['reviewer']:
            raise ValueError('content_reviewer_cannot_confirm_own_release')
        if not package['payload']['complete']:
            raise ValueError('incomplete_package')
        with self.connect() as conn:
            begin_write(conn)
            row = conn.execute('SELECT * FROM publication_workflows WHERE id=?', (identity,)).fetchone()
            if row is None:
                raise KeyError('workflow_not_found')
            approvals = json.loads(row['approvals'])
            if row['state'] != 'awaiting_confirmations' or row['revision'] != request.expected_revision:
                raise ValueError('workflow_state_or_revision_changed')
            if actor in {a['subject'] for a in approvals}:
                raise ValueError('independent_second_confirmer_required')
            approvals.append({'subject': actor, 'reason': request.reason})
            state = 'ready' if len(approvals) == 2 else 'awaiting_confirmations'
            conn.execute('UPDATE publication_workflows SET approvals=?,state=?,revision=revision+1 WHERE id=?',
                         (json.dumps(approvals, ensure_ascii=False), state, identity))
            self.event(conn, identity, actor, 'confirmed', request.reason)
        return self.get(identity)

    def withdraw(self, identity, actor, request, revoke=None):
        with self.connect() as conn:
            begin_write(conn)
            row = conn.execute('SELECT * FROM publication_workflows WHERE id=?', (identity,)).fetchone()
            if row is None:
                raise KeyError('workflow_not_found')
            if row['creator'] != actor:
                raise ValueError('workflow_creator_required')
            if row['revision'] != request.expected_revision or row['state'] not in {
                    'awaiting_confirmations', 'ready', 'publish_failed'}:
                raise ValueError('workflow_cannot_be_withdrawn')
            # The API revokes under the graph writer lock before committing the
            # SQLite withdrawal, fencing an expired worker's possible late commit.
            if revoke is not None:
                revoke(identity)
            conn.execute("UPDATE publication_workflows SET state='withdrawn',revision=revision+1,token_hash='' WHERE id=?",
                         (identity,))
            self.event(conn, identity, actor, 'withdrawn', request.reason)
        return self.get(identity)

    def rotate_token(self, identity, actor, request):
        token = secrets.token_urlsafe(32)
        with self.connect() as conn:
            changed = conn.execute('UPDATE publication_workflows SET token_hash=?,revision=revision+1 '
                "WHERE id=? AND creator=? AND revision=? AND state IN ('awaiting_confirmations','ready','publish_failed')",
                (hashlib.sha256(token.encode()).hexdigest(), identity, actor, request.expected_revision))
            if changed.rowcount != 1:
                raise ValueError('workflow_token_rotation_denied')
            self.event(conn, identity, actor, 'recovery_token_rotated', request.reason)
        return {'workflow': self.get(identity), 'recovery_token': token}

    def publish(self, identity, token, actor, verifier, publisher, receipt_lookup, lease_seconds=180,*,publisher_has_lease=False):
        lease = secrets.token_hex(16)
        with self.connect() as conn:
            begin_write(conn)
            row = conn.execute('SELECT * FROM publication_workflows WHERE id=?', (identity,)).fetchone()
            if row is None:
                raise KeyError('workflow_not_found')
            if not token or not hmac.compare_digest(row['token_hash'], hashlib.sha256(token.encode()).hexdigest()):
                raise ValueError('invalid_recovery_token')
            approvals = json.loads(row['approvals'])
            if actor not in {a['subject'] for a in approvals} or len(approvals) != 2:
                raise ValueError('confirmed_publisher_required')
            if row['state'] == 'published':
                return json.loads(row['receipt'])
            if row['state'] not in {'ready', 'publish_failed', 'publishing'}:
                raise ValueError('two_confirmations_required')
            # A live lease cannot be stolen by another request. An expired worker
            # can still commit late: graph transaction receipt makes that safe.
            if row['state'] == 'publishing' and row['lease_until'] > time.time():
                raise ValueError('publication_already_running')
            conn.execute("UPDATE publication_workflows SET state='publishing',lease=?,lease_until=?,revision=revision+1 WHERE id=?",
                         (lease, time.time()+lease_seconds, identity))
            self.event(conn, identity, actor, 'publishing')
        try:
            receipt = receipt_lookup(identity)
            if receipt is None:
                package = verifier(identity)
                receipt = publisher(package,lease,actor) if publisher_has_lease else publisher(package)
            if receipt.get('status') != 'committed' or receipt.get('publication_id') != identity:
                raise ValueError('invalid_transaction_receipt')
        except Exception as error:
            with self.connect() as conn:
                changed = conn.execute("UPDATE publication_workflows SET state='publish_failed',error_type=?,lease=NULL,lease_until=NULL "
                                      'WHERE id=? AND lease=?', (type(error).__name__, identity, lease))
                if changed.rowcount:
                    self.event(conn, identity, actor, 'publish_failed')
            raise
        with self.connect() as conn:
            changed = conn.execute("UPDATE publication_workflows SET state='published',receipt=?,error_type=NULL,lease=NULL,lease_until=NULL "
                                  'WHERE id=? AND lease=?', (json.dumps(receipt), identity, lease))
            if changed.rowcount != 1:
                raise ValueError('publication_lease_lost_use_receipt_recovery')
            self.event(conn, identity, actor, 'published')
        return receipt
