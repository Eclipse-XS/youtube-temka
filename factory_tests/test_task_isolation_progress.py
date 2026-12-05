"""Regression tests for Incidents C, D, E: clip failure isolation, non-regressing counters, aggregate progress."""
import pytest

from factory import config, media, pipeline, store
from factory.diagnostics import MediaProcessError, diagnostic_report
from factory.models import JobRequest


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA', tmp_path)
    monkeypatch.setattr(config, 'SCRATCH', tmp_path / 'scratch')
    monkeypatch.setattr(config, 'DB', tmp_path / 'jobs.sqlite3')
    monkeypatch.setattr(config, 'RESERVE_BYTES', 0)
    monkeypatch.setenv('FFMPEG_ENCODER', 'x264')


def _make_sample_video(path, duration=18):
    path.parent.mkdir(parents=True, exist_ok=True)
    media.run([
        media.ffmpeg(), '-y', '-hide_banner', '-loglevel', 'error',
        '-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=12',
        '-f', 'lavfi', '-i', 'sine=f=440:r=48000',
        '-t', str(duration), '-c:v', 'libx264', '-c:a', 'aac', '-threads', '2', str(path),
    ])


def test_single_clip_failure_preserves_other_clips_and_recovers_via_targeted_retry(isolated, monkeypatch):
    upload = config.SCRATCH / 'uploads' / 'story.mp4'
    _make_sample_video(upload, duration=18)

    request = JobRequest(
        source='upload:story.mp4',
        rights_confirmed=True,
        workflow='story',
        mode='shorts',
        destination='youtube_shorts',
        start=0,
        end=18,
        minimum=5,
        maximum=8,
        series_overlap=1,
        story_count=3,
        preset='crop',
        audio_mode='silent',
        captions=False,
        save_drive=False,
        max_text_model_calls=0,
    )
    job = store.create(request.model_dump())
    jid = job['id']

    real_download = media.download
    download_calls = []
    injected_failure = {'active': True}

    def flaky_download(src, path, start, end, resolution, audio=False, tick=lambda *_: None):
        download_calls.append((path.name, round(start, 2), round(end, 2)))
        if injected_failure['active'] and 'selected-2' in path.name:
            raise MediaProcessError({
                'category': 'HTTP_503',
                'exit_code': 1,
                'ffmpeg_exit_code': 1,
                'interval': [start, end],
                'retryable': True,
                'action': 'Retry only this interval.',
            })
        return real_download(src, path, start, end, resolution, audio=audio, tick=tick)

    monkeypatch.setattr(media, 'download', flaky_download)

    # First run: clip 2 fails, clips 1 and 3 MUST still succeed and be preserved!
    pipeline.process(store.claim('worker-a'))
    blocked = store.get(jid)
    assert blocked['state'] == 'BLOCKED'
    result = blocked['result']
    assert result['partial_completion'] is True
    assert result['planned_outputs'] == 3
    assert result['validated_outputs'] == 2
    assert result['failed_outputs'] == 1
    assert len(result['outputs']) == 2
    assert {o['name'] for o in result['outputs']} == {'clip-1.mp4', 'clip-3.mp4'}
    assert result['clip_tasks']['0']['status'] == 'completed'
    assert result['clip_tasks']['1']['status'] == 'failed'
    assert result['clip_tasks']['2']['status'] == 'completed'

    # Aggregate stage semantics (Incident E): rendering MUST NOT report 'completed' when 1 of 3 clips failed!
    stages = {s['key']: s for s in blocked['stages']}
    assert stages['rendering']['status'] == 'failed'
    assert stages['rendering']['current'] == 2
    assert stages['rendering']['total'] == 3

    # Diagnostic report is structured and sanitized
    report = diagnostic_report(blocked, store.events(jid), store.operations(jid))
    assert report['progress']['validated_outputs'] == 2
    assert report['progress']['failed_outputs'] == 1
    assert len(report['preserved_artifacts']) == 2

    # Targeted retry of clip index 1 (clip #2): completed clips 1 and 3 must be reused, not re-downloaded!
    injected_failure['active'] = False
    download_calls.clear()
    render_calls = []
    real_render = media.render

    def tracked_render(*args, **kwargs):
        render_calls.append(args[1].name)
        return real_render(*args, **kwargs)

    monkeypatch.setattr(media, 'render', tracked_render)
    assert store.retry_clip(jid, 1) is True
    pipeline.process(store.claim('worker-a'))

    ready = store.get(jid)
    assert ready['state'] == 'READY', ready['error']
    assert ready['result']['validated_outputs'] == 3
    assert ready['result']['failed_outputs'] == 0
    assert ready['result']['partial_completion'] is False
    assert [o['name'] for o in ready['result']['outputs']] == ['clip-1.mp4', 'clip-2.mp4', 'clip-3.mp4']
    # Only clip 2 was downloaded and rendered; clips 1 and 3 reused validated checkpoints!
    assert render_calls == ['clip-2.mp4']
    assert [name for name, _, _ in download_calls] == ['selected-2.mp4']
    stages_after = {s['key']: s for s in ready['stages']}
    assert stages_after['rendering']['status'] == 'completed'
    assert stages_after['rendering']['current'] == 3
    assert stages_after['rendering']['total'] == 3


def test_completed_output_counter_never_regresses_on_retry(isolated):
    job = store.create({'source': 'upload:a.mp4', 'save_drive': False})
    jid = job['id']
    claim = store.claim('worker-a')
    store.update(jid, claim['lease'], result={'timeline_revision': 1, 'clips_completed': 7, 'validated_outputs': 7})
    # Simulated retry attempt reporting clip 1 progress must not regress counter from 7 to 1.
    store.update(jid, claim['lease'], result={'timeline_revision': 1, 'clips_completed': 1, 'validated_outputs': 1})
    current = store.get(jid)
    assert current['result']['clips_completed'] == 7
    assert current['result']['validated_outputs'] == 7
