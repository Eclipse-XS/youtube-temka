import hashlib
import json

import pytest

from factory import assets, config, delivery, drive, media, metadata, pipeline, retention, store
from factory.api import Worker, claim as claim_worker, complete_local, output as get_output
from factory.models import JobRequest


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA', tmp_path)
    monkeypatch.setattr(config, 'SCRATCH', tmp_path / 'scratch')
    monkeypatch.setattr(config, 'DB', tmp_path / 'jobs.sqlite3')
    monkeypatch.setattr(config, 'RESERVE_BYTES', 0)
    monkeypatch.setenv('FFMPEG_ENCODER', 'x264')


@pytest.mark.parametrize('recovery', ['retry', 'local-only'])
def test_failed_drive_delivery_recovers_verified_local_package(storage, monkeypatch, recovery):
    upload = config.SCRATCH / 'uploads' / 'owned.mp4'
    upload.parent.mkdir(parents=True)
    media.run([media.ffmpeg(), '-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
               '-i', 'testsrc2=s=320x180:r=12', '-t', '6', '-c:v', 'libx264', '-threads', '2', str(upload)])
    request = JobRequest(source='upload:owned.mp4', rights_confirmed=True, save_drive=True, end=6,
                         minimum=5, maximum=6, intervals=[(0, 5)], preset='crop', audio_mode='silent',
                         captions=False, max_text_model_calls=0)
    job = store.create(request.model_dump())
    jid = job['id']
    root = config.SCRATCH / jid
    remote_files = {}
    remote_content = {}
    upload_attempts = []

    class FakeDrive:
        def job_folders(self, job_id):
            assert job_id == jid
            pending = store.get(jid)['result']
            assert pending['delivery_plan']['outputs'][0]['validation']['validated']
            assert pending['delivery_worker'] == 'renderer'
            return {folder: folder for folder in ('job', 'shorts', 'thumbnails', 'sources', 'subtitles')}

        def upload(self, path, folder, key, tick):
            contents = path.read_bytes()
            upload_attempts.append(key)
            if key in remote_files:
                assert remote_content[key] == contents
                return {**remote_files[key], 'webViewLink': 'changed-link'}
            remote_content[key] = contents
            remote_files[key] = {'id': key, 'size': str(len(contents)), 'md5Checksum': hashlib.md5(contents).hexdigest()}
            tick(len(contents), len(contents))
            if path.name == 'metadata.json':
                raise ValueError('Drive accepted the upload but its acknowledgment was lost')
            return remote_files[key]

        def close(self):
            pass

    monkeypatch.setattr(drive, 'Drive', FakeDrive)
    pipeline.process(store.claim('renderer'))
    blocked = store.get(jid)
    assert blocked['state'] == 'BLOCKED', blocked['error']
    assert blocked['result']['failure']['code'] == 'DELIVERY_FAILED'
    assert blocked['result']['delivery_state'] == 'FAILED'
    assert blocked['result']['can_complete_locally']
    assert not blocked['result'].get('cloud_verified')
    output = blocked['result']['outputs'][0]
    assert (root / output['name']).is_file()
    assert output['drive']['id'] in remote_files
    assert len(upload_attempts) == len(remote_files)
    first_versions = {entry['name']: entry['publishing_metadata']['version'] for entry in blocked['result']['outputs']}

    def forbidden(*args, **kwargs):
        pytest.fail('An upload-only retry started processing the original source')

    monkeypatch.setattr(pipeline, 'preflight', forbidden)
    monkeypatch.setattr(pipeline, 'transcribe_chunks', forbidden)
    monkeypatch.setattr(media, 'probe', forbidden)
    monkeypatch.setattr(media, 'render', forbidden)
    monkeypatch.setattr(metadata, 'generate_outputs', forbidden)
    monkeypatch.setattr(delivery, 'write_json_atomic', forbidden)
    if recovery == 'local-only':
        monkeypatch.setattr(drive, 'Drive', forbidden)
        ready = complete_local(jid)
        assert ready['state'] == 'READY' and ready['error'] is None
        result = ready['result']
        assert result['delivery_state'] == 'LOCAL_ONLY' and not result['cloud_verified']
        assert 'failure' not in result and 'can_complete_locally' not in result
        assert result['delivery_plan'] is None and result['delivery_worker'] is None
        assert ready['request']['save_drive'] is False and ready['request']['publish_automatic'] is False
        assert {item['name']: item['publishing_metadata']['version'] for item in result['outputs']} == first_versions
        assert (root / result['outputs'][0]['edit_source']['local']).is_file()
        assert get_output(jid, output['name'], None).path == root / output['name']
        assert len(upload_attempts) == len(remote_files)
        assert not store.retry(jid)
        return
    assert store.retry(jid)
    assert store.get(jid)['result']['delivery_state'] == 'WAITING_WORKER'
    assert store.claim('other-worker') is None
    pipeline.process(store.claim('renderer'))

    ready = store.get(jid)
    assert ready['state'] == 'READY', ready['error']
    assert ready['result']['cloud_verified'] and ready['result']['delivery_state'] == 'DELIVERED'
    assert ready['result']['delivery_plan'] is None and ready['result']['delivery_worker'] is None
    assert len(upload_attempts) == len(remote_files) * 2
    assert not root.exists()
    delivered = json.loads(remote_content[jid + '-metadata.json'])
    assert {entry['name']: entry['publishing_metadata']['version'] for entry in delivered['outputs']} == first_versions
    assert delivered['outputs'][0]['drive']['id'] == output['drive']['id']


@pytest.mark.parametrize('damage', ['missing', 'modified', 'outside'])
def test_corrupt_saved_package_blocks_before_network(storage, monkeypatch, damage):
    request = JobRequest(source='https://example.com/owned.mp4', rights_confirmed=True, save_drive=True)
    job = store.create(request.model_dump())
    jid = job['id']
    initial = store.claim('remote-renderer', remote=True)
    root = config.SCRATCH / jid
    root.mkdir()
    video = root / 'clip-1.mp4'
    video.write_bytes(b'owned export')
    for filename in ('transcript.json', 'reproducibility.json', 'timeline.json'):
        (root / filename).write_text('{}', encoding='utf-8')
    output = {'name': video.name, 'output_hash': hashlib.sha256(video.read_bytes()).hexdigest(),
              'validation': {'validated': True}}
    plan = delivery.prepare(root, 'shorts', {'outputs': [output]}, {})
    if damage == 'missing':
        video.unlink()
    elif damage == 'modified':
        video.write_bytes(b'bad checksum')
    else:
        plan['files'][video.name]['video']['name'] = '../unrelated.mp4'
    store.update(jid, initial['lease'], state='BLOCKED', result={'outputs': [output], 'delivery_plan': plan,
                                                                'delivery_worker': 'remote-renderer'})
    monkeypatch.setattr(drive, 'Drive', lambda: pytest.fail('Invalid local package must never use Drive'))
    with pytest.raises(ValueError):
        store.complete_locally(jid)
    assert store.get(jid)['state'] == 'BLOCKED'
    monkeypatch.setattr(pipeline, 'preflight', lambda: pytest.fail('Invalid local package must not trigger rendering'))
    monkeypatch.setattr(assets, 'manifest', lambda *_: pytest.fail('Delivery retry must not require render assets'))
    assert store.retry(jid)
    assert store.claim('controller') is None
    pipeline.process(claim_worker(Worker(worker='remote-renderer')))
    blocked = store.get(jid)
    assert blocked['state'] == 'BLOCKED'
    assert blocked['result']['failure']['code'] == 'DELIVERY_FAILED'
    assert blocked['result']['delivery_plan'] == plan
    assert root.is_dir()


def test_local_completion_does_not_overwrite_concurrent_retry(storage, monkeypatch):
    job = store.create({'source': 'upload:owned.mp4', 'save_drive': True})
    jid = job['id']
    claim = store.claim('renderer')
    (config.SCRATCH / jid).mkdir()
    store.update(jid, claim['lease'], state='BLOCKED', result={'delivery_plan': {}, 'delivery_worker': 'renderer'})

    def verify(*_args):
        assert store.retry(jid)
        return []

    monkeypatch.setattr(delivery, 'local_outputs', verify)
    with pytest.raises(ValueError, match='changed during verification'):
        store.complete_locally(jid)
    assert store.get(jid)['state'] == 'QUEUED'


def test_keeps_legacy_remote_metadata_bytes_and_retries_package_registration(storage, monkeypatch):
    request = JobRequest(source='https://example.com/owned.mp4', rights_confirmed=True, save_drive=True)
    job = store.create(request.model_dump())
    jid = job['id']
    initial = store.claim('renderer')
    root = config.SCRATCH / jid
    root.mkdir()
    video = root / 'clip-1.mp4'
    contents = b'owned export'
    video.write_bytes(contents)
    for filename in ('transcript.json', 'reproducibility.json', 'timeline.json'):
        (root / filename).write_text('{}', encoding='utf-8')
    output = {'name': video.name, 'output_hash': hashlib.sha256(contents).hexdigest(),
              'validation': {'validated': True}, 'title': 'New draft'}

    def reference(key, contents):
        return {'id': key, 'size': str(len(contents)), 'md5Checksum': hashlib.md5(contents).hexdigest()}

    recorded_video = reference(jid + '-' + video.name, contents)
    legacy = {'job_id': jid, 'outputs': [{**output, 'title': 'Legacy approved title',
                                        'drive': {**recorded_video, 'webViewLink': 'old'}}]}
    old_bytes = json.dumps(legacy, indent=2).encode('utf-8')
    (root / 'metadata.json').write_bytes(old_bytes)
    plan = delivery.prepare(root, 'shorts', {'job_id': jid, 'outputs': [output]}, {})
    store.update(jid, initial['lease'], state='BLOCKED', result={'outputs': [output], 'delivery_plan': plan,
                                                                'delivery_worker': 'renderer'})

    class ExistingDrive:
        def job_folders(self, job_id):
            return {'shorts': 'shorts', 'job': 'job'}

        def upload(self, path, folder, key, tick):
            if path.name == 'metadata.json':
                assert path.read_bytes() == old_bytes
            return {**reference(key, path.read_bytes()), 'webViewLink': 'new'}

        def close(self):
            pass

    def fail_registration(job):
        assert job['result']['cloud_verified'] and job['state'] == 'UPLOADING'
        raise RuntimeError('Temporary registration failure')

    register = retention.register
    monkeypatch.setattr(drive, 'Drive', ExistingDrive)
    monkeypatch.setattr(retention, 'register', fail_registration)
    assert store.retry(jid)
    pipeline.process(store.claim('renderer'))
    blocked = store.get(jid)
    assert blocked['state'] == 'BLOCKED' and blocked['result']['cloud_verified']
    assert blocked['result']['outputs'][0]['title'] == 'Legacy approved title'
    assert (root / 'metadata.json').read_bytes() == old_bytes

    monkeypatch.setattr(retention, 'register', register)
    monkeypatch.setattr(drive, 'Drive', lambda: pytest.fail('Verified delivery is not uploaded again'))
    assert store.retry(jid)
    pipeline.process(store.claim('renderer'))
    assert store.get(jid)['state'] == 'READY'
    with store.connect() as db:
        assert db.execute('SELECT job FROM retention_packages WHERE job=?', (jid,)).fetchone()['job'] == jid
