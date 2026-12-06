import pytest
from fastapi.testclient import TestClient

from factory import config, store
from factory.api import app
from factory.models import JobRequest
from factory.render_timeline import build


@pytest.fixture
def browser(monkeypatch, tmp_path):
    token = 'fixture-factory-brand-token-12345678'
    monkeypatch.setattr(config, 'DATA', tmp_path)
    monkeypatch.setattr(config, 'SCRATCH', tmp_path / 'scratch')
    monkeypatch.setattr(config, 'DB', tmp_path / 'factory.db')
    monkeypatch.setattr(config, 'TOKEN', token)
    monkeypatch.setattr(config, 'RESERVE_BYTES', 0)
    monkeypatch.setenv('FACTORY_LOCAL_WORKER', '0')
    monkeypatch.setenv('FACTORY_ANALYTICS', '0')
    monkeypatch.setenv('FACTORY_PUBLISHER', '0')
    with store.connect() as db:
        db.execute('INSERT INTO channels(id,alias,title) VALUES(?,?,?)', ('test', 'test', 'Test'))
    yield lambda: TestClient(app, headers={'Authorization': f'Bearer {token}'})


def test_brand_kits_are_versioned_and_isolated_by_mode(browser):
    shorts = '/api/channels/test/brand-kit/shorts'
    longs = '/api/channels/test/brand-kit/longs'
    with browser() as editor, browser() as another_browser:
        assert editor.get(shorts).json()['revision'] == 0
        saved = editor.put(shorts, json={'revision': 0, 'settings': {'hook_color': '#FAAB01'}})
        assert saved.status_code == 200 and saved.json()['revision'] == 1
        assert another_browser.get(shorts).json()['settings'] == {'hook_color': '#FAAB01'}
        assert another_browser.get(longs).json()['revision'] == 0
        stale = another_browser.put(shorts, json={'revision': 0, 'settings': {'hook_color': '#000000'}})
        assert stale.status_code == 409
        invalid = editor.put(longs, json={'revision': 0, 'settings': {'publish_automatic': True}})
        assert invalid.status_code == 422


def test_job_pins_selected_brand_revision_and_override(browser):
    job = {'source': 'upload:brand-fixture.mp4', 'rights_confirmed': True, 'publish_channel': 'test',
           'brand_kit_revision': 1, 'cta_text': 'Per-job message', 'save_drive': False}
    shorts = '/api/channels/test/brand-kit/shorts'
    owned = config.SCRATCH / 'uploads' / 'brand-fixture.mp4'
    owned.parent.mkdir(exist_ok=True)
    owned.touch()
    with browser() as client:
        client.put(shorts, json={'revision': 0, 'settings': {'hook_color': '#FAAB01', 'cta_text': 'Shared message'}})
        created = client.post('/api/jobs', json=job)
        assert created.status_code == 201, created.text
        updated = client.put(shorts, json={'revision': 1, 'settings': {'hook_color': '#000000'}})
        assert updated.json()['revision'] == 2
        another_v1 = client.post('/api/jobs', json=job)
        assert another_v1.json()['request']['hook_color'] == '#FAAB01'
        wrong_mode = client.post('/api/jobs', json={**job, 'mode': 'longs'})
        assert wrong_mode.status_code == 422
    stored = store.get(created.json()['id'])['request']
    assert stored['hook_color'] == '#FAAB01' and stored['cta_text'] == 'Per-job message'
    timeline = build([{'start_seconds': 0, 'end_seconds': 5}], JobRequest.model_validate(stored), {'source-1': 5}, 1)
    assert timeline['brand_kit'] == {'channel': 'test', 'mode': 'shorts', 'revision': 1}
