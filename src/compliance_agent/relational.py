"""Explicit SQLite/PostgreSQL transaction boundary for the five state stores.

Only bind markers are adapted; schema, conflict handling and ordering are chosen
by each repository. PostgreSQL does not execute or translate SQLite DDL/PRAGMA.
"""
from contextlib import contextmanager
import os
import json
from pathlib import Path
import sqlite3


def runtime_backend():
    backend=os.getenv('COMPLIANCE_RELATIONAL_BACKEND','sqlite')
    if backend not in {'sqlite','postgres'}:raise ValueError('invalid_relational_backend')
    from .settings import ROOT
    selection=Path(os.getenv('COMPLIANCE_STATE_SELECTION',str(ROOT/'data/runtime/state-backend.json')))
    if selection.exists():
        marker=json.loads(selection.read_text(encoding='utf-8'))
        if marker.get('backend')!=backend:raise RuntimeError('state_backend_cutover_mismatch_no_dual_writes')
        if marker.get('knowledge_mode','legacy')!=os.getenv('COMPLIANCE_KNOWLEDGE_MODE','legacy'):
            raise RuntimeError('knowledge_mode_cutover_mismatch')
    return backend


def pg_parameters():
    filename=os.getenv('COMPLIANCE_PG_PASSWORD_FILE')
    if not filename:raise ValueError('project_postgres_password_file_required')
    return dict(host=os.getenv('COMPLIANCE_PG_HOST','state-db'),
                port=int(os.getenv('COMPLIANCE_PG_PORT','5432')),
                dbname=os.getenv('COMPLIANCE_PG_DATABASE','compliance'),
                user=os.getenv('COMPLIANCE_PG_USER','compliance'),
                password=Path(filename).read_text(encoding='utf-8').strip(),
                connect_timeout=5,options='-c statement_timeout=15000 -c lock_timeout=10000')


class Record(dict):
    """Named reads and legacy positional reads share the same column order."""
    def __getitem__(self,key):
        return tuple(self.values())[key] if isinstance(key,int) else super().__getitem__(key)


def record_factory(cursor):
    names=[column.name for column in (cursor.description or [])]
    return lambda values:Record(zip(names,values))


def bind_markers(sql):
    # No value interpolation. Ignore markers inside SQL string/identifier literals.
    output=[];quote=None;i=0
    while i<len(sql):
        char=sql[i]
        if quote:
            output.append('%%' if char=='%' else char)
            if char==quote:
                if i+1<len(sql) and sql[i+1]==quote:output.append(sql[i+1]);i+=1
                else:quote=None
        elif char in {"'",'"'}:quote=char;output.append(char)
        elif char=='?':output.append('%s')
        elif char=='%':output.append('%%')
        else:output.append(char)
        i+=1
    return ''.join(output)


class PostgresConnection:
    dialect='postgres'
    def __init__(self,raw):self.raw=raw;self.locked=False
    def begin_write(self):
        if not self.locked:
            self.raw.execute('SELECT pg_advisory_xact_lock(724190321)')
            self.locked=True
    def execute(self,sql,parameters=None):
        from .observability import exporting
        if not exporting.get() and sql.lstrip().split(None,1)[0].upper() in {'INSERT','UPDATE','DELETE'}:self.begin_write()
        if parameters is None:return self.raw.execute(sql)
        return self.raw.execute(bind_markers(sql),parameters)


@contextmanager
def connect(path,backend='sqlite'):
    from .observability import span
    with span('db.relational',backend=backend):
        with _connect(path,backend) as conn:yield conn


@contextmanager
def _connect(path,backend='sqlite'):
    if backend=='sqlite':
        raw=sqlite3.connect(path,timeout=10);raw.row_factory=sqlite3.Row
        try:
            with raw:yield raw
        finally:raw.close()
    elif backend=='postgres':
        import psycopg
        # Never catch and fallback to SQLite: one selected fact source only.
        with psycopg.connect(**pg_parameters(),row_factory=record_factory) as raw:
            yield PostgresConnection(raw)
    else:raise ValueError('invalid_relational_backend')


def begin_write(conn):
    if isinstance(conn,PostgresConnection):
        # Small-state demo: serialize multi-statement critical sections globally.
        # Heartbeats/CAS single statements do not need this lock. No throughput claim.
        conn.begin_write()
    else:conn.execute('BEGIN IMMEDIATE')


def require_schema(path):
    with connect(path,'postgres') as conn:
        if conn.execute('SELECT version FROM state_schema WHERE id=1').fetchone()[0] not in {1,2,3,4}:
            raise RuntimeError('state_schema_upgrade_required')


def database_errors():
    try:
        import psycopg
        return (sqlite3.Error,psycopg.Error)
    except ImportError:return (sqlite3.Error,)
