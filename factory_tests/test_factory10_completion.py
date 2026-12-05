"""Integration tests for Factory 10 completion: Longs source balance, multimodal signals,
action-aware framing, Brand Kit logo rendering, and Drive-independent local publishing."""
import hashlib
import json

import httpx
import pytest

from factory import compilation, config, framing, media, publisher, render_timeline, signals, store
from factory.models import CompilationSource, JobRequest


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA', tmp_path)
    monkeypatch.setattr(config, 'SCRATCH', tmp_path / 'scratch')
    monkeypatch.setattr(config, 'DB', tmp_path / 'jobs.sqlite3')
    monkeypatch.setattr(config, 'RESERVE_BYTES', 0)
    monkeypatch.setenv('FFMPEG_ENCODER', 'x264')


def _candidate(src, idx, start, length=20.0, score=70.0, category='vehicle_crash'):
    return {
        'source_id': src,
        'source_fingerprint': src,
        'source_offset': 0.0,
        'start_seconds': start,
        'end_seconds': start + length,
        'event_seconds': start + 4.0,
        'score': score,
        'source_frame_times': [start + 2.0, start + 4.0, start + 6.0],
        'visual_review': {
            'category': category,
            'uncertain': False,
            'setup': 'Setup',
            'observation': 'Payoff',
            'trigger_frame': 2,
            'payoff_frame': 3,
        },
        'evidence': {'follow_through_samples': [start + 7.0]},
    }


def test_longs_balanced_allocation_meets_20pct_tolerance_for_15min_multi_source():
    # 5 equivalent sources, 15-minute (900s) compilation -> ~180s per source (±20% => 144-216s)
    # Even when source-1 has slightly higher raw scores, Balanced mode must prevent source-1 dominance!
    sources = [CompilationSource(source=f'upload:s{i}.mp4', source_id=f'source-{i}') for i in range(1, 6)]
    prefs = {s.source_id: s for s in sources}
    groups = []
    for i, s in enumerate(sources, 1):
        base_score = 92.0 if i == 1 else 78.0
        group = [_candidate(s.source_id, j, j * 30.0, length=20.0, score=base_score - j * 0.1) for j in range(15)]
        groups.append(group)

    selected, duration, narrative = compilation.plan_gameplay(
        groups, count=60, target=900.0, source_preferences=prefs, balance_mode='balanced',
    )
    assert 855.0 <= duration <= 945.0  # ±5% of 900s
    assert len(selected) > 20  # Exceeds old 20-scene ceiling!
    balance = narrative['source_balance']
    assert balance['mode'] == 'balanced'
    assert balance['all_within_tolerance'] is True
    for sid, info in balance['sources'].items():
        assert 144.0 <= info['selected_seconds'] <= 216.0, f'{sid} got {info["selected_seconds"]}s'
        assert abs(info['deviation_pct']) <= 20.0


def test_longs_weighted_and_chronological_modes_behave_distinctly():
    s1 = CompilationSource(source='upload:a.mp4', source_id='source-1', priority=2.0)
    s2 = CompilationSource(source='upload:b.mp4', source_id='source-2', priority=1.0)
    prefs = {'source-1': s1, 'source-2': s2}
    groups = [
        [_candidate('source-1', j, j * 30.0, length=20.0, score=75.0) for j in range(10)],
        [_candidate('source-2', j, j * 30.0, length=20.0, score=75.0) for j in range(10)],
    ]
    sel_w, dur_w, nar_w = compilation.plan_gameplay(groups, 20, 180.0, prefs, balance_mode='weighted')
    assert nar_w['source_contributions']['source-1'] > nar_w['source_contributions']['source-2']

    sel_c, dur_c, nar_c = compilation.plan_gameplay(groups, 20, 180.0, prefs, balance_mode='chronological')
    keys = [(c['source_id'], c['start_seconds']) for c in sel_c]
    assert keys == sorted(keys)


def test_multimodal_signals_discover_audio_reaction_and_low_motion_candidates():
    # Low-motion localized visual joke at 12s + silent-motion audio reaction spike at 42s + high-motion peak at 72s
    events = []
    for t in range(0, 100):
        tf = float(t)
        motion = 0.005
        local = 0.005
        audio = 0.005
        if t == 12:
            local = 0.09
            motion = 0.01
        elif t == 42:
            audio = 0.14
            motion = 0.006
        elif t == 72:
            motion = 0.12
            local = 0.12
        events.append((tf, motion, audio, local))
    coverage = {'fps': 1, 'black_intervals': []}
    req = JobRequest(source='upload:g.mp4', rights_confirmed=True, workflow='highlights',
                     ranking_profile='gameplay_only', minimum=10, maximum=20, count=5,
                     gameplay_low_signal_fraction=0.25)
    cands = signals.gameplay_candidates(events, [], req, 100.0, 'Session', coverage, 'source-1', limit=10)
    kinds = {c['proposal_kind'] for c in cands}
    assert 'motion' in kinds
    assert 'local_motion' in kinds
    assert 'audio_reaction' in kinds


def test_action_aware_framing_and_brand_kit_logo_placement_render_cleanly(isolated):
    # Create a 6-second 640x360 video with a bright moving box on the right half so action_crop tracks it.
    src = config.SCRATCH / 'uploads' / 'action.mp4'
    src.parent.mkdir(parents=True, exist_ok=True)
    media.run([
        media.ffmpeg(), '-y', '-hide_banner', '-loglevel', 'error',
        '-f', 'lavfi', '-i', 'color=c=black:s=640x360:r=12:d=6',
        '-f', 'lavfi', '-i', 'color=c=white:s=96x96:r=12:d=6',
        '-filter_complex', "[0:v][1:v]overlay=x='360+80*sin(t*2.5)':y=120",
        '-c:v', 'libx264', '-threads', '2', str(src),
    ])
    traj, info = framing.action_trajectory(src, 6.0)
    assert traj is not None and info['strategy'] == 'action_tracking'
    assert info['confident_samples'] >= 1

    # Also test Brand Kit logo placement/opacity/fade in actual FFmpeg render
    logo_dir = config.DATA / 'logos'
    logo_dir.mkdir(parents=True, exist_ok=True)
    logo = logo_dir / 'brand.png'
    media.run([media.ffmpeg(), '-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
               '-i', 'color=c=red:s=64x64', '-frames:v', '1', str(logo)])
    out = config.SCRATCH / 'branded-action.mp4'
    req = JobRequest(
        source='upload:action.mp4', rights_confirmed=True, mode='shorts',
        framing_strategy='action_crop', audio_mode='silent', captions=False,
        logo_asset='brand.png', logo_position='bottom_left', logo_size=0.15,
        logo_opacity=0.8, logo_margin=24, logo_animation='fade', save_drive=False,
    )
    rendered = media.render(src, out, {'language': None, 'segments': []}, 0, 5, req, preview=True)
    assert rendered.is_file() and rendered.stat().st_size > 1000
    report = json.loads(rendered.with_suffix('.validation.json').read_text(encoding='utf-8'))
    assert report['validated'] is True
    assert report['framing']['strategy'] == 'action_tracking'


def test_publisher_publishes_validated_local_mp4_without_google_drive(isolated, monkeypatch):
    # Create a READY job with LOCAL_ONLY validated MP4 (no Drive upload!)
    jid_job = store.create({'source': 'upload:local.mp4', 'save_drive': False, 'mode': 'shorts'})
    jid = jid_job['id']
    root = config.SCRATCH / jid
    root.mkdir(parents=True, exist_ok=True)
    mp4 = root / 'clip-1.mp4'
    payload = b'0123456789abcdef' * 4  # 64 bytes
    mp4.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    claim = store.claim('worker-a')
    store.update(jid, claim['lease'], state='READY', result={
        'delivery_state': 'LOCAL_ONLY',
        'cloud_verified': False,
        'outputs': [{
            'name': 'clip-1.mp4',
            'title': 'Local highlight',
            'approved': True,
            'render_id': f'{jid}:1',
            'approved_render_id': f'{jid}:1',
            'output_hash': digest,
            'validation': {'validated': True},
        }],
    })
    with store.connect() as db:
        db.execute("INSERT INTO channels(id,alias,title,daily_limit,public_allowed,automatic) VALUES('ch-local','local_alias','Local Channel',5,1,0)")

    # Ensure Drive is NEVER touched when publishing a local artifact!
    uploaded = bytearray()
    monkeypatch.setattr(publisher, 'CHUNK', 16)
    monkeypatch.setattr(publisher, 'token_file', lambda alias: alias)

    def handler(request):
        path = request.url.path
        if path.endswith('/channels'):
            return httpx.Response(200, json={'items': [{'id': 'ch-local'}]})
        if path.endswith('/videos') and request.method == 'POST':
            return httpx.Response(200, headers={'Location': 'https://www.googleapis.com/upload/session/local-1'})
        if path.endswith('/session/local-1') and request.method == 'PUT':
            uploaded.extend(request.content)
            if len(uploaded) < len(payload):
                return httpx.Response(308, headers={'Range': f'bytes=0-{len(uploaded) - 1}'})
            return httpx.Response(200, json={'id': 'yt-local-vid-1'})
        if path.endswith('/videos') and request.method == 'GET':
            return httpx.Response(200, json={'items': [{'snippet': {'channelId': 'ch-local'}, 'status': {'privacyStatus': 'private', 'uploadStatus': 'uploaded'}}]})
        raise AssertionError(f'Unexpected request: {request.method} {request.url}')

    class FakeYouTube:
        def __init__(self, _token):
            self.client = httpx.Client(transport=httpx.MockTransport(handler))
        def request(self, method, url, **kwargs):
            return self.client.request(method, url, **kwargs)
        def close(self):
            self.client.close()

    monkeypatch.setattr(publisher, 'youtube_client', lambda alias: FakeYouTube(alias))
    monkeypatch.setattr(publisher, 'Drive', lambda *a, **kw: pytest.fail('Google Drive must not be opened for local-artifact publication'))

    pid = publisher.enqueue(jid, 0, 'ch-local', title='Local publish test', description='No Drive required', privacy='private')
    pub = publisher.claim()
    assert pub and pub['id'] == pid
    publisher.upload(pub)

    record = publisher.history()[0]
    assert record['state'] == 'PUBLISHED'
    assert record['video_id'] == 'yt-local-vid-1'
    assert bytes(uploaded) == payload
