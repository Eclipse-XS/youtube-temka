import pytest

from factory import config, content_profiles, edit_director, retrieval_planner
from factory.models import JobRequest
from factory.render_timeline import validate_scene_edits


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA', tmp_path)
    monkeypatch.setattr(config, 'SCRATCH', tmp_path / 'scratch')
    monkeypatch.setattr(config, 'DB', tmp_path / 'jobs.sqlite3')


def test_builtin_content_profiles_cover_required_domains_and_differ_meaningfully(isolated_db):
    profiles = {p['id']: p['spec'] for p in content_profiles.list_profiles()}
    required = {
        'gaming_comedy', 'general_gameplay', 'competitive_gaming',
        'podcast_interview', 'stream_highlights', 'irl_reaction',
        'educational', 'general_visual', 'custom',
    }
    assert required <= set(profiles)
    # Profiles must actually differ in signals, framing, and editing policy, not just labels.
    assert profiles['gaming_comedy']['ranking_mode'] == 'gameplay_only'
    assert profiles['gaming_comedy']['editing']['allow_replay'] is True
    assert profiles['podcast_interview']['ranking_mode'] == 'general_highlights'
    assert profiles['podcast_interview']['framing_strategy'] == 'face_crop'
    assert profiles['podcast_interview']['editing']['allow_sfx'] is False
    assert profiles['educational']['editing']['default_intensity'] == 'clean'
    assert profiles['general_visual']['captions_enabled'] is False


def test_custom_content_profile_persists_with_optimistic_concurrency(isolated_db):
    from fastapi import HTTPException

    saved = content_profiles.api_save_profile(
        'indie_racing',
        content_profiles.ProfileSave(
            revision=0,
            spec={'name': 'Indie Racing', 'framing_strategy': 'action_crop', 'ranking_mode': 'gameplay_only'},
        ),
    )
    assert saved['revision'] == 1
    assert content_profiles.get_profile('indie_racing')['spec']['name'] == 'Indie Racing'

    with pytest.raises(HTTPException) as conflict:
        content_profiles.api_save_profile(
            'indie_racing',
            content_profiles.ProfileSave(revision=0, spec={'name': 'Stale Write'}),
        )
    assert conflict.value.status_code == 409

    updated = content_profiles.api_save_profile(
        'indie_racing',
        content_profiles.ProfileSave(
            revision=1,
            spec={'name': 'Indie Racing v2', 'framing_strategy': 'blur_background'},
        ),
    )
    assert updated['revision'] == 2
    assert content_profiles.get_profile('indie_racing', revision=1)['spec']['name'] == 'Indie Racing'
    assert content_profiles.get_profile('indie_racing', revision=2)['spec']['name'] == 'Indie Racing v2'


def _confirmed_candidate(category='vehicle_crash', trigger=2.0, payoff=3.0, audio_onset=0.01, contrast=0.8, motion=0.09):
    return {
        'id': 1,
        'source_id': 'source-1',
        'source_offset': 0.0,
        'start_seconds': 0.0,
        'end_seconds': 12.0,
        'event_seconds': trigger,
        'source_frame_times': [1.0, trigger, payoff, payoff + 1.0],
        'visual_review': {
            'category': category,
            'uncertain': False,
            'trigger_frame': 2,
            'payoff_frame': 3,
            'action_focus': {'x': 0.62, 'y': 0.45},
            'observation': 'Vehicle launches over barrier and lands upside down',
        },
        'evidence': {
            'motion': motion,
            'local_motion': 0.08,
            'audio_onset': audio_onset,
            'score_components': {
                'visible_payoff': 0.85,
                'comedic_contrast': contrast,
            },
        },
    }


def test_edit_director_intensity_modes_and_valid_timeline_edits():
    cand = _confirmed_candidate()
    req_manual = JobRequest(source='upload:a.mp4', rights_confirmed=True, workflow='highlights',
                            ranking_profile='gameplay_only', editing_intensity='manual')
    out_manual = edit_director.direct_scene(cand, req_manual)
    assert 'effects' not in out_manual and 'sounds' not in out_manual

    req_focused = JobRequest(source='upload:a.mp4', rights_confirmed=True, workflow='highlights',
                             ranking_profile='gameplay_only', editing_intensity='focused')
    out_focused = edit_director.direct_scene(cand, req_focused)
    assert len(out_focused.get('effects', [])) == 1
    assert out_focused['effects'][0]['kind'] == 'punch_in'
    assert not out_focused.get('sounds')
    assert out_focused['edit_decisions']
    validate_scene_edits(out_focused, 12.0)

    req_expr = JobRequest(source='upload:a.mp4', rights_confirmed=True, workflow='highlights',
                          ranking_profile='gameplay_only', gameplay_focus='comedy', editing_intensity='expressive')
    history = []
    out_expr = edit_director.direct_scene(cand, req_expr, history=history)
    kinds = {fx['kind'] for fx in out_expr.get('effects', [])}
    assert 'animated_zoom' in kinds
    assert 'replay' in kinds  # Fast vehicle crash gets an instant replay
    assert out_expr.get('sounds') and out_expr['sounds'][0]['kind'] in ('impact', 'bass_hit')
    validate_scene_edits(out_expr, 12.0)

    # Anti-spam: second consecutive scene varies spatial effect and suppresses back-to-back temporal effect.
    out_expr2 = edit_director.direct_scene(_confirmed_candidate(category='npc_behavior'), req_expr, scene_id='2', history=history)
    assert out_expr2['effects'][0]['kind'] == 'punch_in'
    assert not any(fx['kind'] in ('replay', 'freeze_frame', 'slow_motion') for fx in out_expr2['effects'])
    validate_scene_edits(out_expr2, 12.0)


def test_edit_director_exercises_restraint_on_unconfirmed_evidence():
    unconfirmed = _confirmed_candidate()
    unconfirmed['visual_review']['uncertain'] = True
    req = JobRequest(source='upload:a.mp4', rights_confirmed=True, workflow='highlights',
                     ranking_profile='gameplay_only', editing_intensity='expressive')
    out = edit_director.direct_scene(unconfirmed, req)
    assert 'effects' not in out and 'sounds' not in out
    assert out['edit_decisions'][0]['effect_type'] == 'restraint_unconfirmed_evidence'


def test_retrieval_planner_coalesces_dense_story_and_keeps_sparse_ranged():
    # 30 sequential 40s parts with 3s overlap across a 20-min remote VOD
    story_intervals = []
    pos = 0.0
    for _ in range(30):
        story_intervals.append((pos, min(1200.0, pos + 43.0)))
        pos += 40.0
    plan = retrieval_planner.plan_retrieval(
        'https://example.com/vod', 1200.0, story_intervals, is_local=False, resolution=720,
    )
    assert plan['strategy'] in ('coalesced_blocks', 'full_bounded_acquisition')
    assert plan['block_count'] <= 6
    assert plan['estimated_savings_pct'] >= 80.0
    covered_members = sorted(idx for b in plan['blocks'] for idx in b['member_indices'])
    assert covered_members == list(range(30))

    # Sparse highlights across a 2-hour VOD stay independent ranged downloads
    sparse = [(120.0, 150.0), (1800.0, 1835.0), (5400.0, 5430.0)]
    sparse_plan = retrieval_planner.plan_retrieval(
        'https://example.com/vod', 7200.0, sparse, is_local=False, resolution=720,
    )
    assert sparse_plan['strategy'] == 'independent_ranges'
    assert sparse_plan['block_count'] == 3

    # Local source avoids remote transfer completely
    local_plan = retrieval_planner.plan_retrieval('upload:game.mp4', 1200.0, story_intervals, is_local=True)
    assert local_plan['strategy'] == 'local_direct'
    assert local_plan['block_count'] == 0
