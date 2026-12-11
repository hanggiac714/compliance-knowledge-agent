"""Forward-only state schema ladder; current versions are verified, not replayed."""
from .relational import connect


def apply():
    with connect(None,'postgres') as conn:before=conn.execute('SELECT version FROM state_schema WHERE id=1').fetchone()[0]
    if before not in {1,2,3,4}:raise ValueError('unsupported_state_schema')
    version=before
    if version==1:
        from .knowledge_store import install_schema
        install_schema();version=2
    if version==2:
        from .model_circuit import install_schema
        install_schema();version=3
    if version==3:
        from .observability import install_schema
        install_schema();version=4
    required=['jobs','events','attempts','review_changes','sessions','turns','governance_cases','governance_events',
        'publication_packages','publication_workflows','publication_workflow_events','knowledge_snapshots','knowledge_head',
        'knowledge_releases','knowledge_outbox','knowledge_events','model_circuits','trace_spans','task_traces']
    with connect(None,'postgres') as conn:
        present={row[0] for row in conn.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public'")}
        actual=conn.execute('SELECT version FROM state_schema WHERE id=1').fetchone()[0]
    if not set(required)<=present or actual!=4:raise ValueError('schema_verification_failed')
    return dict(before=before,after=actual,verified_tables=len(required),changed=before!=actual)
