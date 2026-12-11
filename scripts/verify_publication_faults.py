"""Run inside this project's API container: isolated known synthetic fault cases.

Uses real Neo4j transactions and a separate SQLite workflow file. No existing
ingestion jobs are processed. Synthetic committed nodes remain as audit evidence.
"""
import json
from datetime import date
from pathlib import Path
import tempfile
import uuid
from compliance_agent.backend import build_graph
from compliance_agent.contracts import Clause
from compliance_agent.ingestion import IngestionQueue, draft_document
from compliance_agent.contracts import PolicyVersion
from compliance_agent.publication_review import build_review_package
from compliance_agent.publication_workflow import PublicationWorkflow, ConfirmationRequest
from compliance_agent.publication_import import publish_package, lookup_receipt, revoke_publication
from compliance_agent.settings import ROOT, neo4j_driver, neo4j_database


def main():
    identity = uuid.uuid4().hex[:10]
    scratch = ROOT/'data/runtime'/('publication-fault-'+identity)
    scratch.mkdir(parents=True)
    workflow = PublicationWorkflow(scratch/'workflows.sqlite3')
    graph = build_graph(date(2026,11,15), 'admin')
    driver = neo4j_driver()
    checks = {}
    packages, tokens = [], []
    try:
        for index in range(2):
            source = scratch/(str(index)+'.md')
            source.write_text('# 合成事务故障演示\n## 审批\n合成事务申请'+identity+str(index)+'由部门负责人审批。\n',encoding='utf-8')
            version = PolicyVersion(id='VER-FAULT-'+identity+str(index), policy_id='POL-FAULT-'+identity+str(index),
                                    effective_from=date(2026,1,1), status='active')
            data = draft_document(ROOT, source, version, '合成事务申请'+identity+str(index))
            queue = IngestionQueue(scratch/(str(index)+'.sqlite3'), ROOT)
            job = queue.register(data)[0]
            queue.process(lambda text: {'facts':[{'kind':'role','value':'部门负责人','quote':'由部门负责人审批'}]},limit=1)
            candidate = Clause.model_validate(queue.get(job)['result']['candidate'])
            queue.approve(job, candidate, 'synthetic-content-reviewer')
            package = build_review_package(queue.get(job), graph, ROOT, date(2026,11,15), 'synthetic-admin-one')
            result = workflow.create(package, 'synthetic-admin-one')
            workflow.confirm(package,'synthetic-admin-one',ConfirmationRequest(expected_revision=0,reason='已核对合成事务演示字段'))
            workflow.confirm(package,'synthetic-admin-two',ConfirmationRequest(expected_revision=1,reason='独立核对已知合成资料与影响'))
            packages.append(package);tokens.append(result['recovery_token'])
        first, second = packages
        # Fail inside the transaction after writing a clause. Both data and
        # publication receipt must be rolled back by the real graph transaction.
        def injected(package):
            return publish_package(driver,neo4j_database(),package,ROOT,fail_after=1)
        try:
            workflow.publish(first['id'],tokens[0],'synthetic-admin-one',lambda _:first,injected,
                             lambda key:lookup_receipt(driver,neo4j_database(),key))
        except RuntimeError:
            pass
        checks['transaction_failure_keeps_workflow_retryable'] = workflow.get(first['id'])['state']=='publish_failed'
        clause_id = first['payload']['proposal']['clauses'][0]['id']
        with driver.session(database=neo4j_database()) as session:
            count = session.run('MATCH (c:Clause {id:$id}) RETURN count(c) AS n',id=clause_id).single()['n']
        checks['real_failed_transaction_left_no_clause_or_receipt'] = count==0 and lookup_receipt(driver,neo4j_database(),first['id']) is None
        # Commit successfully then lose the acknowledgement at application layer.
        def lose_ack(package):
            publish_package(driver,neo4j_database(),package,ROOT)
            raise ConnectionError('synthetic acknowledgement loss')
        try:
            workflow.publish(first['id'],tokens[0],'synthetic-admin-two',lambda _:first,lose_ack,
                             lambda key:lookup_receipt(driver,neo4j_database(),key))
        except ConnectionError:
            pass
        checks['graph_commit_recorded_before_lost_ack'] = lookup_receipt(driver,neo4j_database(),first['id']) is not None
        def must_not_run(_):
            raise AssertionError('already committed release must use graph receipt')
        recovered = PublicationWorkflow(workflow.path).publish(first['id'],tokens[0],'synthetic-admin-one',must_not_run,must_not_run,
            lambda key:lookup_receipt(driver,neo4j_database(),key))
        checks['restarted_workflow_recovers_graph_receipt'] = recovered['publication_id']==first['id'] and workflow.get(first['id'])['state']=='published'
        with driver.session(database=neo4j_database()) as session:
            count = session.run('MATCH (r:CompliancePublication {id:$id}) RETURN count(r) AS n',id=first['id']).single()['n']
        checks['exactly_one_publication_receipt'] = count==1
        # Both packages were reviewed against the same catalogue. The first
        # commit changes it, so the second cannot consume old confirmations.
        try:
            workflow.publish(second['id'],tokens[1],'synthetic-admin-two',lambda _:second,
                             lambda p:publish_package(driver,neo4j_database(),p,ROOT),
                             lambda key:lookup_receipt(driver,neo4j_database(),key))
        except ValueError:
            pass
        checks['stale_catalogue_rejected_inside_graph_transaction'] = workflow.get(second['id'])['state']=='publish_failed' and lookup_receipt(driver,neo4j_database(),second['id']) is None
        current_workflow = workflow.get(second['id'])
        withdrawn = workflow.withdraw(second['id'],'synthetic-admin-one',ConfirmationRequest(
            expected_revision=current_workflow['revision'],reason='图谱已变更，撤回旧快照以重新准备审核'),
            lambda key:revoke_publication(driver,neo4j_database(),key))
        checks['failed_workflow_can_be_withdrawn_with_graph_fence'] = withdrawn['state']=='withdrawn'
        # Refreshing a stale in-memory package cannot bypass the persisted revocation.
        stale_override = dict(second)
        fresh_graph = build_graph(date(2026,11,15),'admin')
        try:
            from compliance_agent.governance import visible_catalogue,clause_digest
            stale_override['payload'] = second['payload'] | {'catalogue_fingerprints':{
                key:clause_digest(c) for key,c in visible_catalogue(fresh_graph).items()}}
        finally:fresh_graph.close()
        try:
            publish_package(driver,neo4j_database(),stale_override,ROOT)
            checks['late_worker_cannot_commit_after_withdrawal'] = False
        except ValueError:
            checks['late_worker_cannot_commit_after_withdrawal'] = lookup_receipt(driver,neo4j_database(),second['id']) is None
        result={'passed':all(checks.values()),'checks':checks,'environment':'real independent Neo4j transactions + isolated durable SQLite workflow',
                'scope':'controlled fixture extraction and known synthetic transaction faults, not real model quality',
                'publication_ids':[p['id'] for p in packages],
                'limitations':['Serializes project importer writes; direct Cypher outside this service is not governed.']}
        path=ROOT/'reports/advanced-publication-faults.json'
        path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(result,ensure_ascii=True));assert result['passed']
    finally:
        graph.close();driver.close()


if __name__=='__main__':
    main()
