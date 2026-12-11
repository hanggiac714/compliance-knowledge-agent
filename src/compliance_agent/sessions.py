"""Identity-owned SQLite sessions with optimistic write protection."""
import json
from pathlib import Path
import sqlite3
from .relational import connect as state_connect, begin_write, require_schema, database_errors


class SessionConflict(ValueError):pass
class SessionAccessDenied(ValueError):pass


class SessionStore:
    def __init__(self,path:Path, *, backend="sqlite"):
        self.path=path
        self.backend=backend
        if backend=="postgres":
            require_schema(self.path)
            return
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            begin_write(conn)
            conn.execute('CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY,subject TEXT NOT NULL,role TEXT NOT NULL,as_of TEXT NOT NULL,revision INTEGER NOT NULL,pending TEXT)')
            conn.execute('CREATE TABLE IF NOT EXISTS turns (session_id TEXT NOT NULL,revision INTEGER NOT NULL,question TEXT NOT NULL,status TEXT NOT NULL,answer TEXT NOT NULL,PRIMARY KEY(session_id,revision))')
            columns={row[1] for row in conn.execute('PRAGMA table_info(sessions)')}
            if 'pending_context' not in columns:
                conn.execute("ALTER TABLE sessions ADD COLUMN pending_context TEXT NOT NULL DEFAULT '{}' ")

    def connect(self):
        return state_connect(self.path,self.backend)

    def read(self,session_id,principal,as_of):
        with self.connect() as conn:
            row=conn.execute('SELECT * FROM sessions WHERE id=?',(session_id,)).fetchone()
        if row is None:return {'revision':0,'pending':None,'pending_context':{}}
        if row['subject']!=principal.subject or row['role']!=principal.role:
            raise SessionAccessDenied('session_belongs_to_another_identity')
        if row['as_of']!=as_of:
            raise SessionConflict('session_date_changed_start_new_session')
        return dict(row)|{'pending_context':json.loads(row['pending_context'])}

    def save(self,session_id,principal,as_of,revision,pending,question,status,answer,context=None):
        with self.connect() as conn:
            begin_write(conn)
            row=conn.execute('SELECT * FROM sessions WHERE id=?',(session_id,)).fetchone()
            if row and (row['subject']!=principal.subject or row['role']!=principal.role):
                raise SessionAccessDenied('session_belongs_to_another_identity')
            if (row['revision'] if row else 0)!=revision:
                raise SessionConflict('session_changed_retry_turn')
            if row and row['as_of']!=as_of:
                raise SessionConflict('session_date_changed_start_new_session')
            if row:
                conn.execute('UPDATE sessions SET revision=?,pending=?,pending_context=? WHERE id=?',
                    (revision+1,pending,json.dumps(context or {},ensure_ascii=False),session_id))
            else:
                conn.execute('INSERT INTO sessions(id,subject,role,as_of,revision,pending,pending_context) VALUES(?,?,?,?,?,?,?)',
                    (session_id,principal.subject,principal.role,as_of,1,pending,json.dumps(context or {},ensure_ascii=False)))
            conn.execute('INSERT INTO turns VALUES(?,?,?,?,?)',(session_id,revision+1,question,status,answer))

    def history(self,session_id,principal):
        with self.connect() as conn:
            owner=conn.execute('SELECT subject,role FROM sessions WHERE id=?',(session_id,)).fetchone()
            if owner is None:return []
            if owner['subject']!=principal.subject or owner['role']!=principal.role:
                raise SessionAccessDenied('session_belongs_to_another_identity')
            return [dict(row) for row in conn.execute('SELECT revision,question,status,answer FROM turns WHERE session_id=? ORDER BY revision',(session_id,))]
