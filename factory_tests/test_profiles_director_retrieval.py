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


def test_content_profile_ranking_weights_signals_and_highlights_affect_ranking(isolated_db):
    from copy import deepcopy
    from factory import highlights, pipeline, signals

    comedic = {
        'source_id': 'source-1', 'start_seconds': 10.0, 'end_seconds': 24.0, 'event_seconds': 14.0,
        'heuristic_score': 20.0, 'semantic_score': None, 'score': 20.0,
        'visual_review_state': 'model_hypothesis', 'category': 'npc_behavior',
        'evidence': {'score_components': {
            'visible_payoff': False, 'context_clarity': True, 'comedic_contrast': True,
            'event_completeness': False, 'visual_comprehensibility': True, 'technical_quality': 1.0, 'novelty': None,
        }},
    }
    action = {
        'source_id': 'source-1', 'start_seconds': 40.0, 'end_seconds': 54.0, 'event_seconds': 44.0,
        'heuristic_score': 20.0, 'semantic_score': None, 'score': 20.0,
        'visual_review_state': 'model_hypothesis', 'category': 'combat_fail',
        'evidence': {'score_components': {
            'visible_payoff': True, 'context_clarity': False, 'comedic_contrast': False,
            'event_completeness': True, 'visual_comprehensibility': False, 'technical_quality': 1.0, 'novelty': None,
        }},
    }

    # Custom comedy-heavy profile vs competitive profile must flip ordering on identical candidates
    custom_spec = deepcopy(content_profiles.BUILTIN_PROFILES['gaming_comedy'])
    custom_spec['id'] = 'comedy_heavy_test'
    custom_spec['name'] = 'Comedy Heavy Test'
    custom_spec['ranking_weights'] = {
        'visible_payoff': 5, 'context_clarity': 15, 'comedic_contrast': 60,
        'event_completeness': 5, 'visual_comprehensibility': 10, 'technical_quality': 2, 'novelty': 3,
    }
    content_profiles.api_save_profile('comedy_heavy_test', content_profiles.ProfileSave(revision=0, spec=custom_spec))

    cands_comedy = [deepcopy(comedic), deepcopy(action)]
    req_comedy = content_profiles.apply_profile(JobRequest(
        source='upload:a.mp4', rights_confirmed=True, workflow='highlights', content_profile='comedy_heavy_test',
    ))
    pipeline.rank_gameplay(cands_comedy, req_comedy, 1080)

    cands_comp = [deepcopy(comedic), deepcopy(action)]
    req_comp = content_profiles.apply_profile(JobRequest(
        source='upload:a.mp4', rights_confirmed=True, workflow='highlights', content_profile='competitive_gaming',
    ))
    pipeline.rank_gameplay(cands_comp, req_comp, 1080)

    assert cands_comedy[0]['category'] == 'npc_behavior'
    assert cands_comp[0]['category'] == 'combat_fail'
    assert cands_comedy[0]['semantic_score'] != cands_comp[1]['semantic_score']
    assert cands_comedy[0]['ranking_profile_applied']['profile'] == 'comedy_heavy_test'
    assert cands_comp[0]['ranking_profile_applied']['profile'] == 'competitive_gaming'

    # Signals discovery consumes profile detection_signals and context window
    events = [(float(t), 0.005, 0.005, 0.005) for t in range(60)]
    events[20] = (20.0, 0.01, 0.005, 0.09)  # localized motion
    events[40] = (40.0, 0.14, 0.005, 0.02)  # global motion
    cov = {'fps': 1.0, 'black_intervals': []}
    req_gc = content_profiles.apply_profile(JobRequest(
        source='upload:a.mp4', rights_confirmed=True, workflow='highlights', content_profile='gaming_comedy', minimum=8, maximum=30,
    ))
    req_cg = content_profiles.apply_profile(JobRequest(
        source='upload:a.mp4', rights_confirmed=True, workflow='highlights', content_profile='competitive_gaming', minimum=8, maximum=30,
    ))
    gc_props = signals.gameplay_candidates(events, [], req_gc, 60.0, 't', cov, 'source-1', 10)
    cg_props = signals.gameplay_candidates(events, [], req_cg, 60.0, 't', cov, 'source-1', 10)
    gc_local = next(c for c in gc_props if c['proposal_kind'] == 'local_motion')
    cg_local = next(c for c in cg_props if c['proposal_kind'] == 'local_motion')
    assert gc_local['heuristic_score'] > cg_local['heuristic_score']  # gaming_comedy weights local_motion 0.9 vs 0.75

    # Speech highlights heuristics consume profile ranking_weights
    transcript = {'language': 'en', 'segments': [
        {'start': 0.0, 'end': 8.0, 'text': 'This explains the complete concept with clear structure and concrete examples.'},
        {'start': 8.0, 'end': 18.0, 'text': 'Every part connects logically so the audience understands the exact takeaway.'},
    ]}
    req_edu = content_profiles.apply_profile(JobRequest(
        source='upload:a.mp4', rights_confirmed=True, workflow='highlights', content_profile='educational', minimum=10, maximum=40,
    ))
    req_vis = content_profiles.apply_profile(JobRequest(
        source='upload:a.mp4', rights_confirmed=True, workflow='highlights', content_profile='general_visual', minimum=10, maximum=40,
    ))
    edu_h = highlights.heuristics(transcript, req_edu)
    vis_h = highlights.heuristics(transcript, req_vis)
    assert edu_h and vis_h and edu_h[0].score > vis_h[0].score

