"""Offline, digest-verified import; original SQLite files are never modified."""
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from .relational import connect,begin_write

GROUPS={
    'sessions':['sessions','turns'],
    'ingestion':['jobs','events','attempts','review_changes'],
    'governance':['governance_cases','governance_events','publication_packages',
                  'publication_workflows','publication_workflow_events'],
}
TABLES=[table for tables in GROUPS.values() for table in tables]
IDENTITIES={'jobs':'position','events':'sequence','governance_events':'seq','publication_workflow_events':'seq'}


def digest(rows):
    encoded=sorted(json.dumps(dict(row),sort_keys=True,ensure_ascii=False,separators=(',',':')) for row in rows)
    return hashlib.sha256(('\n'.join(encoded)).encode()).hexdigest()


def snapshot_sources(paths,destination):
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=False)
    data={};manifest={}
    for group,tables in GROUPS.items():
        source=Path(paths[group]).resolve()
        if not source.is_file():raise ValueError('source_database_missing_'+group)
        backup=destination/(group+'.sqlite3')
        with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as original:
            with sqlite3.connect(backup) as copy:original.backup(copy)
        with sqlite3.connect(backup) as conn:
            conn.row_factory=sqlite3.Row
            available={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if available!=set(tables):raise ValueError('unexpected_source_tables_'+group)
            for table in tables:
                query='SELECT *,rowid AS position FROM jobs ORDER BY rowid' if table=='jobs' else 'SELECT * FROM '+table
                rows=[dict(row) for row in conn.execute(query)]
                if table in {'jobs','publication_workflows'} and any(
                    row.get('lease_until',0) and row['lease_until']>time.time()
                    and row['state'] in {'extracting','publishing'} for row in rows):
                    raise ValueError('active_lease_quiesce_workers_first')
                data[table]=rows
                manifest[table]=dict(count=len(rows),sha256=digest(rows))
    return data,manifest


def current_manifest(conn):
    return {table:dict(count=len(rows),sha256=digest(rows)) for table in TABLES
            for rows in [[dict(row) for row in conn.execute('SELECT * FROM '+table)]]}


def import_sqlite(paths,snapshot_directory,*,inject_failure=False):
    data,manifest=snapshot_sources(paths,snapshot_directory)
    identity=digest([manifest])
    with connect(None,'postgres') as conn:
        begin_write(conn)
        exists=conn.execute("SELECT to_regclass('public.state_schema') IS NOT NULL AS present").fetchone()[0]
        if not exists:
            schema=(Path(__file__).parent/'migrations/001_state.sql').read_text(encoding='utf-8')
            for statement in schema.split(';'):
                if statement.strip():conn.execute(statement)
        prior=conn.execute('SELECT source_digest FROM state_import WHERE id=1').fetchone()
        if prior:
            if prior[0]!=identity or current_manifest(conn)!=manifest:
                raise ValueError('target_changed_or_source_differs_no_overwrite')
            return dict(status='already_imported',source_digest=identity,tables=manifest,verified=True)
        if any(row['count'] for row in current_manifest(conn).values()):raise ValueError('nonempty_target_requires_manual_review')
        inserted=0
        for table in TABLES:
            allowed={r['column_name'] for r in conn.execute(
                'SELECT column_name FROM information_schema.columns WHERE table_schema=\'public\' AND table_name=?',(table,))}
            for row in data[table]:
                columns=list(row)
                # Identifiers come exclusively from audited local schema, not request input.
                if set(columns)!=allowed:raise ValueError('source_schema_mismatch_'+table)
                conn.execute('INSERT INTO '+table+'('+','.join(columns)+') VALUES('+','.join('?' for _ in columns)+')',tuple(row[c] for c in columns))
                inserted+=1
                if inject_failure and inserted==1:raise RuntimeError('injected_import_interruption')
        if inject_failure:raise RuntimeError('injected_import_interruption')
        for table,column in IDENTITIES.items():
            conn.execute("SELECT setval(pg_get_serial_sequence(?,?),COALESCE(MAX("+column+"),0)+1,false) FROM "+table,(table,column))
        if current_manifest(conn)!=manifest:raise RuntimeError('migration_digest_mismatch')
        conn.execute('INSERT INTO state_import VALUES(1,?,?)',(identity,json.dumps(manifest,sort_keys=True)))
        return dict(status='imported',source_digest=identity,tables=manifest,verified=True)
