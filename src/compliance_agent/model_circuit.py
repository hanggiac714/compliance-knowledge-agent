"""Shared circuit state; a leased half-open probe is fenced by generation."""
import os
from pathlib import Path
import time
import uuid
from .relational import connect,begin_write,runtime_backend
from .settings import ROOT

SCHEMA='CREATE TABLE IF NOT EXISTS model_circuits (id TEXT PRIMARY KEY,state TEXT NOT NULL,failures INTEGER NOT NULL,generation INTEGER NOT NULL,open_until DOUBLE PRECISION NOT NULL,probe TEXT,probe_until DOUBLE PRECISION)'


def install_schema():
    with connect(None,'postgres') as conn:
        begin_write(conn)
        if conn.execute('SELECT version FROM state_schema WHERE id=1').fetchone()[0] not in {2,3}:
            raise ValueError('schema2_required_before_model_state')
        conn.execute(SCHEMA)
        conn.execute('UPDATE state_schema SET version=3 WHERE id=1 AND version=2')


class CircuitOpen(ValueError):pass


class CircuitStore:
    def __init__(self):
        self.backend=runtime_backend()
        self.path=Path(os.getenv('COMPLIANCE_LLM_STATE_DB',str(ROOT/'data/runtime/model-circuit.sqlite3')))
        if self.backend=='sqlite':
            self.path.parent.mkdir(parents=True,exist_ok=True)
            with self.connect() as conn:conn.execute(SCHEMA)

    def connect(self):return connect(self.path,self.backend)

    def admit(self,identity,timeout):
        now=time.time();probe=None
        with self.connect() as conn:
            begin_write(conn)
            conn.execute("INSERT INTO model_circuits VALUES(?,'closed',0,0,0,NULL,NULL) ON CONFLICT(id) DO NOTHING",(identity,))
            row=conn.execute('SELECT * FROM model_circuits WHERE id=?',(identity,)).fetchone()
            if row['state']=='open' and row['open_until']>now:raise CircuitOpen('model_circuit_open')
            generation=row['generation']
            if row['state']!='closed':
                if row['state']=='half_open' and row['probe_until']>now:raise CircuitOpen('model_probe_in_progress')
                generation+=1;probe=uuid.uuid4().hex
                conn.execute("UPDATE model_circuits SET state='half_open',generation=?,probe=?,probe_until=? WHERE id=?",
                    (generation,probe,now+timeout+5,identity))
            return generation,probe

    def finish(self,identity,ticket,success,*,cooldown=15):
        generation,probe=ticket
        with self.connect() as conn:
            begin_write(conn)
            row=conn.execute('SELECT * FROM model_circuits WHERE id=?',(identity,)).fetchone()
            if row is None or row['generation']!=generation or row['probe']!=probe:return
            if success:
                conn.execute("UPDATE model_circuits SET state='closed',failures=0,generation=generation+1,open_until=0,probe=NULL,probe_until=NULL WHERE id=?",(identity,))
            elif probe or row['failures']+1>=3:
                conn.execute("UPDATE model_circuits SET state='open',failures=failures+1,generation=generation+1,open_until=?,probe=NULL,probe_until=NULL WHERE id=?",(time.time()+cooldown,identity))
            else:conn.execute('UPDATE model_circuits SET failures=failures+1 WHERE id=?',(identity,))

    def status(self,identity):
        with self.connect() as conn:row=conn.execute('SELECT state,failures,open_until FROM model_circuits WHERE id=?',(identity,)).fetchone()
        return dict(row) if row else dict(state='closed',failures=0,open_until=0)

    def abandon(self,identity,ticket):
        generation,probe=ticket
        if probe is None:return
        with self.connect() as conn:
            conn.execute("UPDATE model_circuits SET state='open',generation=generation+1,open_until=0,probe=NULL,probe_until=NULL WHERE id=? AND generation=? AND probe=?",
                         (identity,generation,probe))
