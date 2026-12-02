from concurrent.futures import ThreadPoolExecutor

import pytest

from core_ai import db, execution_policy, models, worker


def configure(signed, **values):
    response = signed.put('/api/v1/execution-policy', json=values)
    assert response.status_code == 200, response.json()


def test_opt_in_slots_bound_concurrent_claims_and_respect_model_caps(signed, work):
    configure(signed, inference_slots=3, model_slots=1)
    for model in ('first', 'first', 'second', 'second', 'third'):
        assert signed.post('/api/v1/runs', json={**work, 'model': model}).status_code == 201
    with ThreadPoolExecutor(max_workers=5) as pool:
        claimed = [job for job in pool.map(lambda _: worker.claim(), range(5)) if job]
    assert {job['model'] for job in claimed} == {'first', 'second', 'third'}
    first = next(job for job in claimed if job['model']=='first')
    worker.finish(first['id'], 'SUCCEEDED', 'Complete')
    assert worker.claim()['model'] == first['model']


def test_scheduler_services_waiting_project_before_previous_project(signed, work):
    configure(signed, inference_slots=2)
    other = signed.post('/api/v1/projects', json={'name': 'Alternate project'}).json()['id']
    for project in (work['project_id'], work['project_id'], other):
        assert signed.post('/api/v1/runs', json={**work, 'project_id': project}).status_code == 201
    assert str(worker.claim_work()[1]['project_id']) == work['project_id']
    assert str(worker.claim_work()[1]['project_id']) == other
    assert worker.claim_work() == (None, None)


def test_expired_lease_cannot_finalize(signed, work):
    ident = signed.post('/api/v1/runs', json=work).json()['id']
    worker.claim()
    db.query("UPDATE runs SET lease_until=now()-interval '1 second' WHERE id=%s", (ident,))
    worker.finish(ident, 'SUCCEEDED', 'Late completion')
    worker.recover_tasks()
    assert signed.get('/api/v1/runs/'+ident).json()['status'] == 'FAILED'


def test_strict_model_admission_checks_model_identity_capability_and_context(monkeypatch):
    digest = 'a' * 64
    model = {'name': 'local:latest', 'digest': digest, 'size': 100}
    monkeypatch.setattr(models, 'list_models', lambda: {'models': [model]})
    info = {'capabilities': ['completion'], 'context_windows': {'arch.context_length': 8192}}
    monkeypatch.setattr(models, 'inspect_model', lambda _: info)
    policy = execution_policy.Policy(verify_model_metadata=True, expected_model_digests={'local:latest': digest})
    execution_policy.admit_model('local:latest', policy, context_tokens=4096)
    with pytest.raises(ValueError, match='context'):
        execution_policy.admit_model('local:latest', policy, context_tokens=16384)
    model['digest'] = 'b' * 64
    with pytest.raises(ValueError, match='digest'):
        execution_policy.admit_model('local:latest', policy, context_tokens=4096)


def test_queue_metrics_do_not_disclose_jobs(signed, work, monkeypatch):
    monkeypatch.setattr(models, 'provider_status', lambda: {'state': 'online'})
    signed.post('/api/v1/runs', json=work)
    response = signed.get('/api/v1/execution-policy/provider')
    assert response.status_code == 200
    result = response.json()
    assert result['state'] == 'online' and result['queue']['waiting'] == 1
    assert work['prompt'] not in response.text and work['project_id'] not in response.text
