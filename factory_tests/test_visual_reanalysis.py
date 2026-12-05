import json
import time
from contextlib import contextmanager

import httpx
import pytest
from fastapi import HTTPException

from factory import config, media, pipeline, store, visual_review
from factory.api import queue_visual_reanalysis
from factory.models import JobRequest
from factory.progress import MODEL_PROGRESS


def proposal(start, *, semantic_score=None):
    return {'source_id': 'source-1', 'start_seconds': start, 'end_seconds': start + 5,
            'event_seconds': start + 2, 'source_frame_times': [start + 1, start + 2, start + 3],
            'category': 'unknown_event', 'proposal_kind': 'motion', 'semantic_score': semantic_score,
            'heuristic_score': 10, 'editorial_review_required': True, 'evidence': {'score_components': {}}}


@pytest.fixture
def completed_job(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'DATA', tmp_path)
    monkeypatch.setattr(config, 'SCRATCH', tmp_path / 'scratch')
    monkeypatch.setattr(config, 'DB', tmp_path / 'jobs.sqlite3')
    request = JobRequest(source='upload:visual.mp4', rights_confirmed=True, save_drive=False,
                         workflow='highlights', ranking_profile='gameplay_only', visual_model='fixture-model',
                         minimum=5, maximum=8, max_visual_model_calls=1)
    jid = store.create(request.model_dump())['id']
    claim = store.claim('test')
    store.update(jid, claim['lease'], 'READY', result={
        'analysis': 'gameplay_signals', 'analysis_outcome': 'editorial_review_required',
        'candidates': [proposal(0), proposal(1, semantic_score=70), proposal(2)],
        'render_timeline': {'revision': 3}, 'edit_plan': {'revision': 3, 'approved': True},
        'outputs': [{'name': 'clip-1.mp4', 'approved': True, 'output_hash': 'validated-hash'}],
    })
    return jid


def test_operator_reanalysis_uses_real_frames_and_leaves_approved_edit_unchanged(completed_job, monkeypatch):
    jid = completed_job
    uploads = config.SCRATCH / 'uploads'
    uploads.mkdir()
    media.run([media.ffmpeg(), '-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
               '-i', 'testsrc2=s=160x90:r=8', '-t', '8', '-c:v', 'libx264', '-threads', '1', str(uploads / 'visual.mp4')])
    output = config.SCRATCH / jid / 'clip-1.mp4'
    output.parent.mkdir()
    output.write_bytes(b'previous approved export fixture')
    count = 0

    @contextmanager
    def model_session(*_args):
        yield {}

    def generate(_client, _url, payload, _session):
        nonlocal count
        count += 1
        assert len(payload['images']) == 3
        assert all(image.startswith('/9j/') for image in payload['images'])
        assert MODEL_PROGRESS.get().reserve_model('visual', 4096, 400) > 0
        decision = {'category': 'unexpected_collision', 'observation': f'Supported observation {count}',
                    'setup': 'A visible setup', 'trigger_frame': 2, 'payoff_frame': 3,
                    'evidence_frames': [1, 2, 3], 'comprehensible_without_speech': True, 'uncertain': False}
        return httpx.Response(200, json={'response': json.dumps(decision)})

    def forbidden(*_args, **_kwargs):
        pytest.fail('Visual reanalysis must not probe, rescan, transcribe, render or delete the workspace')

    monkeypatch.setattr(visual_review, 'model_session', model_session)
    monkeypatch.setattr(visual_review, 'generate', generate)
    for name in ('source_plan', 'media_signals', 'transcribe_chunks', 'preflight', 'remove_workspace'):
        monkeypatch.setattr(pipeline, name, forbidden)
    monkeypatch.setattr(media, 'render', forbidden)

    original = store.get(jid)
    first = queue_visual_reanalysis(jid)
    assert first['state'] == 'READY' and first['result']['visual_reanalysis']['status'] == 'queued'
    assert store.source_in_use('upload:visual.mp4', 'another-job')
    assert queue_visual_reanalysis(jid)['result']['visual_reanalysis']['attempt'] == 1
    assert store.claim('remote', remote=True) is None
    pipeline.process(store.claim('vision'))
    partial = store.get(jid)['result']
    assert partial['visual_reanalysis']['status'] == 'incomplete'
    assert partial['visual_reanalysis']['confirmed'] == 1
    assert partial['candidates'][2]['semantic_score'] is None

    assert queue_visual_reanalysis(jid)['result']['visual_reanalysis']['attempt'] == 2
    pipeline.process(store.claim('vision'))
    job = store.get(jid)
    result = job['result']
    assert job['state'] == 'READY' and count == 2
    assert result['visual_reanalysis']['status'] == 'completed'
    assert result['analysis_outcome'] == 'editorial_review_required'
    assert not store.source_in_use('upload:visual.mp4', 'another-job')
    assert [item['start_seconds'] for item in result['candidates']] == [0, 1, 2]
    assert result['candidates'][0]['visual_review']['observation'] == 'Supported observation 1'
    assert result['candidates'][1] == original['result']['candidates'][1]
    assert result['candidates'][2]['visual_review']['observation'] == 'Supported observation 2'
    for key in ('render_timeline', 'edit_plan', 'outputs'):
        assert result[key] == original['result'][key]
    assert output.read_bytes() == b'previous approved export fixture'
    assert [op['status'] for op in store.operations(jid)] == ['completed', 'completed']
    with store.connect() as db:
        raw = json.loads(db.execute('SELECT result FROM jobs WHERE id=?', (jid,)).fetchone()['result'])
    assert raw['candidates'] == original['result']['candidates']
    with pytest.raises(HTTPException) as error:
        queue_visual_reanalysis(jid)
    assert error.value.status_code == 409


def test_expiry_and_cancellation_keep_ready_job_and_fence_old_worker(completed_job):
    jid = completed_job
    queue_visual_reanalysis(jid)
    with pytest.raises(InterruptedError, match='visual reanalysis'):
        store.replay_timeline(jid, 3)
    claimed = store.claim('timed-out')
    assert claimed['job']['state'] == 'READY'
    with store.connect() as db:
        db.execute('UPDATE jobs SET seen=? WHERE id=?', (time.time() - 121, jid))
    assert store.claim('waiter') is None
    failed = store.get(jid)
    assert failed['state'] == 'READY' and failed['result']['visual_reanalysis']['status'] == 'failed'
    with pytest.raises(InterruptedError):
        store.update(jid, claimed['lease'])

    queue_visual_reanalysis(jid)
    claimed = store.claim('cancelled')
    store.cancel(jid)
    cancelled = store.get(jid)
    assert cancelled['state'] == 'READY' and cancelled['result']['visual_reanalysis']['status'] == 'cancelled'
    assert cancelled['result']['outputs'] == failed['result']['outputs']
    with pytest.raises(InterruptedError):
        store.update(jid, claimed['lease'])


def test_missing_source_keeps_review_state_and_reports_unavailable_candidates(completed_job, monkeypatch):
    jid = completed_job
    with store.connect() as db:
        db.execute("UPDATE jobs SET state='REVIEW' WHERE id=?", (jid,))

    def unexpected_session(*_args):
        pytest.fail('A missing source must not start a model session')

    monkeypatch.setattr(visual_review, 'model_session', unexpected_session)
    original = store.get(jid)['result']
    queue_visual_reanalysis(jid)
    pipeline.process(store.claim('worker'))
    completed = store.get(jid)
    retry = completed['result']['visual_reanalysis']
    assert completed['state'] == 'REVIEW'
    assert retry['status'] == 'incomplete' and retry['source_unavailable'] == retry['pending'] == 2
    assert completed['result']['outputs'] == original['outputs']
