import json
import sqlite3
import pytest
from compliance_agent.publication_workflow import PublicationWorkflow, ConfirmationRequest


def package(identity='pkg', job='job'):
    return {'id': identity, 'payload': {'job_id': job, 'complete': True, 'reviewer': 'content-reviewer'}}


def confirm(store, actor, revision=0, identity='pkg'):
    return store.confirm(package(identity), actor, ConfirmationRequest(expected_revision=revision, reason='已核对影响范围与差异处理'))


def ready(tmp_path):
    store = PublicationWorkflow(tmp_path/'workflow.sqlite3')
    result = store.create(package(), 'admin-one')
    confirm(store, 'admin-one')
    confirm(store, 'admin-two', 1)
    return store, result['recovery_token']


def test_two_independent_confirmations_revision_and_creator_separation(tmp_path):
    store = PublicationWorkflow(tmp_path/'workflow.sqlite3')
    result = store.create(package(), 'admin-one')
    assert result['recovery_token'] not in json.dumps(store.get('pkg'))
    assert store.create(package(), 'admin-two')['recovery_token'] is None
    with pytest.raises(ValueError, match='own_release'):
        confirm(store, 'content-reviewer')
    confirm(store, 'admin-one')
    with pytest.raises(ValueError, match='independent_second'):
        confirm(store, 'admin-one', 1)
    with pytest.raises(ValueError, match='revision_changed'):
        confirm(store, 'admin-two', 0)
    assert confirm(store, 'admin-two', 1)['state'] == 'ready'
    with pytest.raises(ValueError, match='previous_workflow'):
        store.create(package('different'), 'admin-one')


def test_restart_resume_receipt_is_idempotent_and_token_not_stored(tmp_path):
    store, token = ready(tmp_path)
    calls = []
    receipt = {'status': 'committed', 'publication_id': 'pkg'}
    def publish(p):
        calls.append(p)
        return receipt
    assert PublicationWorkflow(store.path).publish('pkg', token, 'admin-two', lambda _: package(), publish, lambda _: None) == receipt
    assert store.publish('pkg', token, 'admin-two', lambda _: pytest.fail('reverified after commit'), publish, lambda _: None) == receipt
    assert len(calls) == 1
    assert token.encode() not in store.path.read_bytes()
    assert store.get('pkg')['events'][-1]['event'] == 'published'


def test_fail_retry_and_commit_before_lost_ack_uses_graph_receipt(tmp_path):
    store, token = ready(tmp_path)
    receipts = {}
    def lost_ack(p):
        receipts['pkg'] = {'status': 'committed', 'publication_id': 'pkg'}
        raise ConnectionError('sensitive-provider-error')
    with pytest.raises(ConnectionError):
        store.publish('pkg', token, 'admin-one', lambda _: package(), lost_ack, receipts.get)
    assert store.get('pkg')['state'] == 'publish_failed'
    assert 'sensitive-provider-error' not in json.dumps(store.get('pkg'))
    recovered = PublicationWorkflow(store.path).publish('pkg', token, 'admin-two',
        lambda _: pytest.fail('must not reject already committed graph'),
        lambda _: pytest.fail('must not republish'), receipts.get)
    assert recovered['publication_id'] == 'pkg'


def test_withdraw_revoke_token_rotation_and_expired_lease_recovery(tmp_path):
    store, token = ready(tmp_path)
    request = ConfirmationRequest(expected_revision=2, reason='恢复凭证丢失需要安全轮换')
    with pytest.raises(ValueError, match='rotation_denied'):
        store.rotate_token('pkg', 'admin-two', request)
    rotated = store.rotate_token('pkg', 'admin-one', request)['recovery_token']
    with pytest.raises(ValueError, match='invalid_recovery'):
        store.publish('pkg', token, 'admin-one', None, None, None)
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE publication_workflows SET state='publishing',lease='old',lease_until=99999999999 WHERE id='pkg'")
    with pytest.raises(ValueError, match='already_running'):
        store.publish('pkg', rotated, 'admin-two', None, None, lambda _: None)
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE publication_workflows SET lease_until=0 WHERE id='pkg'")
    receipt = {'status': 'committed', 'publication_id': 'pkg'}
    assert store.publish('pkg', rotated, 'admin-two', None, None, lambda _: receipt) == receipt


def test_withdrawal_preserves_audit_and_cannot_restart_same_package(tmp_path):
    store, token = ready(tmp_path)
    request = ConfirmationRequest(expected_revision=2, reason='制度需修订，撤回当前发布审核')
    with pytest.raises(ValueError, match='creator_required'):
        store.withdraw('pkg', 'admin-two', request)
    assert store.withdraw('pkg', 'admin-one', request)['state'] == 'withdrawn'
    with pytest.raises(ValueError, match='invalid_recovery'):
        store.publish('pkg', token, 'admin-two', None, None, None)
    with pytest.raises(ValueError, match='cannot_be_reused'):
        store.create(package(), 'admin-one')
    assert store.create(package('revised'), 'admin-one')['workflow']['state'] == 'awaiting_confirmations'


def test_concurrent_confirmations_only_one_consumes_revision(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    store = PublicationWorkflow(tmp_path/'concurrent.sqlite3')
    store.create(package(),'admin-one')
    def attempt(actor):
        try:
            return confirm(PublicationWorkflow(store.path),actor)['state']
        except ValueError:
            return 'revision_rejected'
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt,['admin-one','admin-two']))
    assert sorted(results) == ['awaiting_confirmations','revision_rejected']
    assert len(store.get('pkg')['approvals']) == 1


def test_active_publication_lease_keeps_second_caller_out(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    store,token = ready(tmp_path)
    entered,release = Event(),Event()
    def publish(p):
        entered.set()
        assert release.wait(5)
        return {'status':'committed','publication_id':'pkg'}
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(store.publish,'pkg',token,'admin-one',lambda _:package(),publish,lambda _:None)
        assert entered.wait(5)
        try:
            with pytest.raises(ValueError,match='already_running'):
                PublicationWorkflow(store.path).publish('pkg',token,'admin-two',None,None,None)
        finally:
            release.set()
        assert future.result()['status']=='committed'
