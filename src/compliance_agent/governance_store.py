"""Durable human review records; no automatic policy mutation or publication."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from .relational import connect as state_connect, begin_write, require_schema, database_errors
from typing import Literal
from pydantic import Field, field_validator
from .contracts import Contract
from .governance import clause_digest


class DecisionRequest(Contract):
    expected_revision: int = Field(ge=0)
    decision: Literal['confirmed_conflict', 'compatible', 'needs_revision']
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator('reason')
    @classmethod
    def meaningful_reason(cls, value):
        if len(value.strip()) < 5:
            raise ValueError('review_reason_too_short')
        return value.strip()


class ReviewConflict(ValueError):
    pass


class StaleEvidence(ValueError):
    pass


class GovernanceStore:
    def __init__(self, path, *, backend="sqlite"):
        self.path = Path(path)
        self.backend=backend
        if backend=="postgres":
            require_schema(self.path)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('CREATE TABLE IF NOT EXISTS governance_cases ('
                         'id TEXT PRIMARY KEY,payload TEXT NOT NULL,state TEXT NOT NULL,'
                         'revision INTEGER NOT NULL,created_at TEXT NOT NULL)')
            conn.execute('CREATE TABLE IF NOT EXISTS governance_events ('
                         'seq INTEGER PRIMARY KEY AUTOINCREMENT,case_id TEXT NOT NULL,'
                         'actor TEXT NOT NULL,decision TEXT NOT NULL,reason TEXT NOT NULL,'
                         'revision INTEGER NOT NULL,at TEXT NOT NULL)')

    def connect(self):
        return state_connect(self.path,self.backend)

    def register(self, candidates):
        with self.connect() as conn:
            for candidate in candidates:
                conn.execute('INSERT INTO governance_cases VALUES (?,?,?,0,?) ON CONFLICT(id) DO NOTHING',
                             (candidate['id'], json.dumps(candidate, ensure_ascii=False, sort_keys=True),
                              'pending_review', datetime.now(timezone.utc).isoformat()))
        return [candidate['id'] for candidate in candidates]

    def get(self, identity):
        with self.connect() as conn:
            row = conn.execute('SELECT * FROM governance_cases WHERE id=?', (identity,)).fetchone()
            if row is None:
                raise KeyError('case_not_visible_or_not_found')
            item = dict(row)
            item['payload'] = json.loads(item['payload'])
            item['events'] = [dict(event) for event in conn.execute(
                'SELECT actor,decision,reason,revision,at FROM governance_events WHERE case_id=? ORDER BY seq',
                (identity,))]
            return item

    def list_visible(self, visible, as_of):
        # Filter before returning IDs or counts. A narrower-role reviewer must
        # never learn that a case involving an invisible clause even exists.
        with self.connect() as conn:
            rows = conn.execute('SELECT id,payload,state,revision FROM governance_cases ORDER BY created_at DESC').fetchall()
        output = []
        for row in rows:
            payload = json.loads(row['payload'])
            ids = set(payload['clause_fingerprints'])
            if payload['as_of'] == str(as_of) and ids <= set(visible):
                output.append({'id': row['id'], 'state': row['state'], 'revision': row['revision'],
                               'as_of': payload['as_of'], 'kind': payload['kind']})
        return output

    @staticmethod
    def authorize(item, visible):
        expected = item['payload']['clause_fingerprints']
        if not set(expected) <= set(visible):
            raise KeyError('case_not_visible_or_not_found')
        if any(clause_digest(visible[identity]) != fingerprint for identity, fingerprint in expected.items()):
            raise StaleEvidence('case_evidence_changed_rescan_required')

    @staticmethod
    def present(item, visible):
        # A case may have been registered by a broader-role reviewer. Reapply
        # relation visibility on read rather than trusting the creator's snapshot.
        for side in item['payload']['sides']:
            side['clause']['dependencies'] = [identity for identity in side['clause']['dependencies']
                                               if identity in visible]
        return item

    def decide(self, identity, request, actor, visible):
        item = self.get(identity)
        self.authorize(item, visible)
        with self.connect() as conn:
            begin_write(conn)
            changed = conn.execute('UPDATE governance_cases SET state=?,revision=revision+1 '
                                   'WHERE id=? AND state=? AND revision=?',
                                   (request.decision, identity, 'pending_review', request.expected_revision))
            if changed.rowcount != 1:
                raise ReviewConflict('case_already_decided_or_revision_changed')
            conn.execute('INSERT INTO governance_events (case_id,actor,decision,reason,revision,at) VALUES (?,?,?,?,?,?)',
                         (identity, actor, request.decision, request.reason.strip(), request.expected_revision+1,
                          datetime.now(timezone.utc).isoformat()))
        return self.present(self.get(identity), visible)
