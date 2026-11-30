from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient
import pytest

from factory import config, library, store
from factory import api


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'TOKEN', 'a' * 40)
    monkeypatch.setattr(config, 'DATA', tmp_path)
    monkeypatch.setattr(config, 'SCRATCH', tmp_path / 'scratch')
    monkeypatch.setattr(config, 'DB', tmp_path / 'jobs.sqlite3')
    monkeypatch.setattr(api, 'preflight', lambda: None)
    config.initialize()
    uploads = config.SCRATCH / 'uploads'
    uploads.mkdir(exist_ok=True)
    (uploads / 'input.mp4').touch()
    return TestClient(api.app, headers={'Authorization': 'Bearer ' + config.TOKEN})


def test_same_submission_reuses_resolved_job_after_inputs_become_unavailable(client, monkeypatch):
    headers = {'Idempotency-Key': '7dd01c90c344449799c76c1005208380'}
    body = {'source': 'upload:input.mp4', 'rights_confirmed': True, 'background_mode': 'random'}
    monkeypatch.setattr(config, 'MODEL', 'initial-model')
    monkeypatch.setattr(library, 'entries', lambda: [
        {'name': 'licensed.mp4', 'kind': 'backgrounds', 'availability': 'AVAILABLE'},
    ])

    first = client.post('/api/jobs', json=body, headers=headers)

    assert first.status_code == 201
    job = first.json()
    assert job['request']['background'] == 'licensed.mp4'
    assert job['request']['llm_model'] == 'initial-model'
    monkeypatch.setattr(library, 'entries', lambda: [])
    monkeypatch.setattr(config, 'MODEL', 'updated-model')
    (config.SCRATCH / 'uploads' / 'input.mp4').unlink()

    replay = client.post('/api/jobs', json={**body, 'start': 0, 'minimum': 20.0}, headers=headers)
    conflict = client.post('/api/jobs', json={**body, 'count': 6}, headers=headers)

    assert replay.status_code == 201
    assert replay.json() == job
    assert conflict.status_code == 409
    assert 'different job request' in conflict.json()['detail']
    assert [row['id'] for row in client.get('/api/jobs').json()] == [job['id']]
    assert len(client.get(f"/api/jobs/{job['id']}/events").json()) == 1


def test_new_keys_and_existing_callers_can_create_identical_jobs(client):
    body = {'source': 'upload:input.mp4', 'rights_confirmed': True}
    responses = [
        client.post('/api/jobs', json=body),
        client.post('/api/jobs', json=body),
        client.post('/api/jobs', json=body, headers={'Idempotency-Key': 'next-create-1'}),
        client.post('/api/jobs', json=body, headers={'Idempotency-Key': 'next-create-2'}),
    ]

    assert [response.status_code for response in responses] == [201] * 4
    assert len({response.json()['id'] for response in responses}) == 4


def test_same_submission_is_inserted_atomically(client, monkeypatch):
    body = {'source': 'upload:input.mp4', 'rights_confirmed': True}
    headers = {'Idempotency-Key': 'concurrent-create'}
    gate = Barrier(2)
    monkeypatch.setattr(api, 'preflight', lambda: gate.wait(timeout=5))
    assert not store.list_jobs()

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.post('/api/jobs', json=body, headers=headers), range(2)))

    assert [response.status_code for response in responses] == [201, 201]
    assert len({response.json()['id'] for response in responses}) == 1
    assert len(store.list_jobs()) == 1
