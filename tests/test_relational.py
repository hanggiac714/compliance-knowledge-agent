from pathlib import Path
import sqlite3
import pytest
from compliance_agent.relational import bind_markers,connect,runtime_backend,record_factory
from compliance_agent.state_migration import snapshot_sources


def test_bound_markers_preserve_literals_and_percent():
    assert bind_markers("SELECT '?' AS literal,? AS value,'10%' AS rate,'it''s?' AS escaped") == "SELECT '?' AS literal,%s AS value,'10%%' AS rate,'it''s?' AS escaped"


def test_nonquery_cursor_has_no_columns():
    from types import SimpleNamespace
    assert record_factory(SimpleNamespace(description=None))([])=={}


def test_selected_backend_fails_closed(monkeypatch,tmp_path):
    monkeypatch.setenv('COMPLIANCE_STATE_SELECTION',str(tmp_path/'selection.json'))
    monkeypatch.setenv('COMPLIANCE_RELATIONAL_BACKEND','typo')
    with pytest.raises(ValueError):runtime_backend()
    monkeypatch.delenv('COMPLIANCE_PG_PASSWORD_FILE',raising=False)
    from compliance_agent.relational import pg_parameters
    with pytest.raises(ValueError):pg_parameters()
    assert not (tmp_path/'state.sqlite3').exists()


def test_cutover_marker_refuses_old_runtime(monkeypatch,tmp_path):
    path=tmp_path/'selection.json';path.write_text('{"backend":"postgres"}')
    monkeypatch.setenv('COMPLIANCE_STATE_SELECTION',str(path))
    monkeypatch.setenv('COMPLIANCE_RELATIONAL_BACKEND','sqlite')
    with pytest.raises(RuntimeError,match='no_dual_writes'):runtime_backend()
    monkeypatch.setenv('COMPLIANCE_RELATIONAL_BACKEND','postgres')
    assert runtime_backend()=='postgres'


def test_sqlite_transaction_rolls_back_and_closes(tmp_path):
    path=tmp_path/'test.db'
    with connect(path) as conn:conn.execute('CREATE TABLE example(id INTEGER)')
    with pytest.raises(RuntimeError):
        with connect(path) as conn:
            conn.execute('INSERT INTO example VALUES(1)')
            raise RuntimeError('abort')
    with connect(path) as conn:assert conn.execute('SELECT COUNT(*) FROM example').fetchone()[0]==0


def test_source_snapshot_rejects_unrecognized_tables_without_mutation(tmp_path):
    path=tmp_path/'sessions.sqlite3'
    with sqlite3.connect(path) as conn:conn.execute('CREATE TABLE unknown(id INTEGER)')
    raw=path.read_bytes()
    with pytest.raises(ValueError,match='unexpected_source_tables'):
        snapshot_sources(dict(sessions=path),tmp_path/'backup')
    assert path.read_bytes()==raw
