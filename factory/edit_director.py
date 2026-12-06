"""Evidence-driven Automatic Edit Director for comedic timing, restraint, and visual clarity.

Transforms verified scene/event evidence and active Content Profile policies into
bounded, non-overlapping timeline effects, sound accents, and transitions while
recording explicit rationale for every automated editorial choice.
"""
from copy import deepcopy

from .content_profiles import resolve_spec
from .audio_edit import PROCEDURAL_SOUNDS


FAST_ACTION_CATEGORIES = {
    'vehicle_crash', 'stunt_fail', 'physics_glitch', 'ragdoll',
    'unexpected_collision', 'combat_fail', 'police_chase_fail',
}
COMEDIC_BEAT_CATEGORIES = {
    'npc_behavior', 'absurd_interaction', 'animation_glitch',
    'visual_reaction', 'unexpected_survival', 'unexpected_death',
}
CATEGORY_SFX_PREFERENCE = {
    'vehicle_crash': ['impact', 'bass_hit'],
    'unexpected_collision': ['impact', 'bass_hit'],
    'stunt_fail': ['whoosh', 'impact'],
    'combat_fail': ['impact', 'comedic_accent'],
    'police_chase_fail': ['whoosh', 'comedic_accent'],
    'physics_glitch': ['comedic_accent', 'whoosh'],
    'animation_glitch': ['comedic_accent'],
    'ragdoll': ['impact', 'comedic_accent'],
    'npc_behavior': ['comedic_accent', 'suspense'],
    'absurd_interaction': ['comedic_accent', 'suspense'],
    'visual_reaction': ['suspense', 'comedic_accent'],
    'unexpected_survival': ['suspense', 'bass_hit'],
    'unexpected_death': ['bass_hit', 'impact'],
}


def _clamp(value, low, high):
    return max(low, min(high, value))


def _resolve_beats(candidate, request):
    """Extract normalized scene-local beat timestamps from structured visual/signal evidence."""
    start = float(candidate['start_seconds'])
    end = float(candidate['end_seconds'])
    duration = max(0.0, end - start)
    offset = float(candidate.get('source_offset', request.start))
    review = candidate.get('visual_review') or {}
    frames = candidate.get('source_frame_times') or []
    evidence = candidate.get('evidence') or {}
    supported = bool(review and not review.get('uncertain', True))

    trigger_local = None
    payoff_local = None
    if supported and review.get('trigger_frame') and 1 <= review['trigger_frame'] <= len(frames):
        trigger_local = frames[review['trigger_frame'] - 1] - offset - start
    elif candidate.get('event_seconds') is not None:
        trigger_local = float(candidate['event_seconds']) - start

    if supported and review.get('payoff_frame') and 1 <= review['payoff_frame'] <= len(frames):
        payoff_local = frames[review['payoff_frame'] - 1] - offset - start
    elif candidate.get('payoff_seconds') is not None:
        payoff_local = float(candidate['payoff_seconds']) - start

    if trigger_local is not None and not (0.0 <= trigger_local <= duration):
        trigger_local = None
    if payoff_local is not None and not (0.0 <= payoff_local <= duration):
        payoff_local = None

    follow_through = [
        float(t) - start for t in evidence.get('follow_through_samples', [])
        if start < float(t) < end
    ]
    reaction_local = max(follow_through) if follow_through else (
        min(duration - 0.3, payoff_local + 1.1) if payoff_local is not None else None
    )
    return {
        'duration': duration,
        'supported': supported,
        'category': review.get('category') or candidate.get('category') or 'unknown_event',
        'action_focus': review.get('action_focus'),
        'trigger': round(trigger_local, 3) if trigger_local is not None else None,
        'payoff': round(payoff_local, 3) if payoff_local is not None else None,
        'reaction': round(reaction_local, 3) if reaction_local is not None else None,
        'audio_onset': float(evidence.get('audio_onset', 0.0) or 0.0),
        'motion': float(evidence.get('motion', 0.0) or 0.0),
        'local_motion': float(evidence.get('local_motion', 0.0) or 0.0),
        'score_components': evidence.get('score_components') or {},
    }


def _dynamic_zoom_scale(focus, beats, max_scale, expressive):
    """Compute purposeful zoom magnitude instead of a fixed magic constant."""
    cx = float(focus.get('x', 0.5))
    cy = float(focus.get('y', 0.5))
    # Details slightly off-center or localized small motion benefit from a slightly stronger push-in,
    # while broad full-frame motion needs restraint so surrounding context stays visible.
    eccentricity = abs(cx - 0.5) + abs(cy - 0.5)
    localized_detail = beats['local_motion'] > max(0.03, beats['motion'] * 1.8)
    base = 1.24 if expressive else 1.16
    if localized_detail:
        base += 0.07
    if eccentricity > 0.35:
        base -= 0.04  # Keep safe margin near edges
    return round(_clamp(base, 1.12, max_scale), 2)


def _choose_sfx(category, allowed_sfx, recent_sfx):
    preferred = CATEGORY_SFX_PREFERENCE.get(category, ['comedic_accent'])
    candidates = [kind for kind in preferred if kind in allowed_sfx and kind in PROCEDURAL_SOUNDS]
    if not candidates:
        candidates = [kind for kind in allowed_sfx if kind in PROCEDURAL_SOUNDS]
    if not candidates:
        return None
    # Avoid repeating the exact same sound effect on consecutive scenes.
    for kind in candidates:
        if not recent_sfx or recent_sfx[-1] != kind:
            return kind
    return candidates[0]


def direct_scene(candidate, request, *, scene_id=None, history=None, profile=None):
    """Produce evidence-grounded effects, sounds, and recorded edit rationale for a single scene.

    Never overwrites explicit manual effects/sounds already placed by the operator.
    """
    result = deepcopy(candidate)
    if request.silence_removal or request.editing_intensity == 'manual':
        return result
    # Preserve operator-supplied manual edits (including explicit empty removals) untouched.
    if 'effects' in result or 'sounds' in result:
        return result

    intensity = request.editing_intensity  # clean | focused | expressive
    if intensity == 'clean':
        result.setdefault('edit_decisions', [{
            'scene_id': str(scene_id or candidate.get('id', '1')),
            'effect_type': 'restraint_clean_cut',
            'start': 0.0,
            'end': round(float(candidate['end_seconds']) - float(candidate['start_seconds']), 3),
            'evidence': 'editing_intensity=clean',
            'purpose': 'Preserve original footage and natural pacing without decorative effects.',
            'confidence': 1.0,
        }])
        return result

    profile = profile or resolve_spec(request)
    editing_cfg = profile.get('editing', {})
    beats = _resolve_beats(candidate, request)
    duration = beats['duration']
    sid = str(scene_id or candidate.get('id', '1'))
    if history is None:
        history = []
    recent_spatial = [h.get('spatial_kind') for h in history[-2:] if h.get('spatial_kind')]
    recent_temporal = [h.get('temporal_kind') for h in history[-2:] if h.get('temporal_kind')]
    recent_sfx = [h.get('sfx_kind') for h in history[-2:] if h.get('sfx_kind')]

    effects = []
    sounds = []
    decisions = []
    expressive = intensity == 'expressive'

    # Only apply visual/comedic effects when semantic review confirmed the event, OR
    # in non-degraded evidence-backed gameplay/visual profiles. Never fabricate unsupported effects.
    if not beats['supported']:
        result.setdefault('edit_decisions', [{
            'scene_id': sid,
            'effect_type': 'restraint_unconfirmed_evidence',
            'start': 0.0,
            'end': round(duration, 3),
            'evidence': 'visual_review_unconfirmed',
            'purpose': 'Avoid unsupported zooms or sound accents when semantic verification is incomplete.',
            'confidence': 1.0,
        }])
        return result

    focus = beats['action_focus']
    payoff = beats['payoff']
    trigger = beats['trigger']
    category = beats['category']
    components = beats['score_components']
    comedic_contrast = float(components.get('comedic_contrast') or 0.0)
    visible_payoff = float(components.get('visible_payoff') or 0.0)

    # 1. Spatial emphasis (punch_in / animated_zoom) onto confirmed action_focus around payoff.
    spatial_kind = None
    if (editing_cfg.get('allow_zoom', True) and focus and payoff is not None
            and 0.45 <= payoff <= duration - 0.55):
        # Restraint rule: in focused mode, skip zoom if two consecutive scenes already zoomed
        # and this scene does not have localized small detail.
        localized = beats['local_motion'] > max(0.03, beats['motion'] * 1.8)
        skip_for_restraint = (not expressive and len(recent_spatial) >= 2 and not localized)
        if not skip_for_restraint:
            lead = 0.25
            hold = 0.65 if expressive else 0.45
            begin = round(_clamp(payoff - lead, 0.05, max(0.05, duration - 0.35)), 3)
            finish = round(_clamp(payoff + hold, begin + 0.25, duration - 0.05), 3)
            if finish - begin >= 0.25:
                scale = _dynamic_zoom_scale(focus, beats, float(editing_cfg.get('max_zoom_scale', 1.3)), expressive)
                # Alternate animated_zoom and punch_in in expressive mode for natural variety.
                if expressive:
                    spatial_kind = 'punch_in' if recent_spatial and recent_spatial[-1] == 'animated_zoom' else 'animated_zoom'
                else:
                    spatial_kind = 'punch_in'
                fx = {
                    'kind': spatial_kind,
                    'start': begin,
                    'end': finish,
                    'scale': scale,
                    'x': round(_clamp(float(focus['x']), 0.12, 0.88), 3),
                    'y': round(_clamp(float(focus['y']), 0.12, 0.88), 3),
                }
                effects.append(fx)
                decisions.append({
                    'scene_id': sid,
                    'effect_type': spatial_kind,
                    'start': begin,
                    'end': finish,
                    'evidence': f'confirmed {category} payoff at {payoff:.2f}s (visible_payoff={visible_payoff:.2f})',
                    'purpose': 'Emphasize confirmed visual focal point without cropping surrounding context.',
                    'spatial_target': {'x': fx['x'], 'y': fx['y'], 'scale': scale},
                    'confidence': round(_clamp(max(visible_payoff, 0.65), 0.5, 0.98), 2),
                })

    # 2. Temporal accent (replay / freeze_frame / slow_motion) — expressive mode & clear evidence only.
    temporal_kind = None
    if expressive and payoff is not None and not recent_temporal:
        span = (payoff - trigger) if (trigger is not None and payoff > trigger) else None
        # 2a. Fast-action instant replay when a quick event has enough tail room to replay cleanly.
        if (editing_cfg.get('allow_replay', False) and category in FAST_ACTION_CATEGORIES
                and span is not None and 0.25 <= span <= 1.6):
            replay_len = round(_clamp(span + 0.5, 0.75, 1.4), 3)
            replay_src_start = round(max(0.0, (trigger if trigger is not None else payoff - 0.6) - 0.15), 3)
            insert_start = round(payoff + 0.85, 3)
            insert_end = round(insert_start + replay_len, 3)
            if replay_src_start + replay_len <= insert_start and insert_end <= duration - 0.25:
                temporal_kind = 'replay'
                effects.append({
                    'kind': 'replay',
                    'start': insert_start,
                    'end': insert_end,
                    'replay_start': replay_src_start,
                })
                decisions.append({
                    'scene_id': sid,
                    'effect_type': 'replay',
                    'start': insert_start,
                    'end': insert_end,
                    'evidence': f'fast {category} action ({span:.2f}s trigger-to-payoff)',
                    'purpose': 'Replay brief fast visual payoff so viewer catches the comedic detail.',
                    'confidence': 0.82,
                })
        # 2b. Comedic beat freeze-frame on high-contrast absurd/NPC payoffs.
        if (temporal_kind is None and editing_cfg.get('allow_freeze_frame', False)
                and category in COMEDIC_BEAT_CATEGORIES and comedic_contrast >= 0.7):
            f_start = round(_clamp(payoff + 0.1, 0.3, duration - 0.8), 3)
            f_end = round(min(duration - 0.2, f_start + 0.55), 3)
            if f_end - f_start >= 0.4:
                temporal_kind = 'freeze_frame'
                effects.append({'kind': 'freeze_frame', 'start': f_start, 'end': f_end})
                decisions.append({
                    'scene_id': sid,
                    'effect_type': 'freeze_frame',
                    'start': f_start,
                    'end': f_end,
                    'evidence': f'high comedic contrast ({comedic_contrast:.2f}) in {category}',
                    'purpose': 'Hold comedic visual beat briefly before reaction continues.',
                    'confidence': round(_clamp(comedic_contrast, 0.6, 0.95), 2),
                })
        # 2c. Brief slow-motion accent on high-motion action when neither replay nor freeze was used.
        if (temporal_kind is None and editing_cfg.get('allow_slow_motion', False)
                and category in FAST_ACTION_CATEGORIES and beats['motion'] >= 0.08):
            s_start = round(_clamp(payoff - 0.2, 0.2, duration - 1.3), 3)
            s_end = round(min(duration - 0.2, s_start + 1.0), 3)
            if s_end - s_start >= 0.6:
                temporal_kind = 'slow_motion'
                effects.append({'kind': 'slow_motion', 'start': s_start, 'end': s_end, 'rate': 0.6})
                decisions.append({
                    'scene_id': sid,
                    'effect_type': 'slow_motion',
                    'start': s_start,
                    'end': s_end,
                    'evidence': f'high motion ({beats["motion"]:.3f}) in {category}',
                    'purpose': 'Slow peak visual action slightly for clarity and comedic impact.',
                    'confidence': 0.78,
                })

    # 3. Evidence-grounded comedic sound accent (never over already-loud audio spikes or silent mode).
    sfx_kind = None
    allowed_sfx = editing_cfg.get('preferred_sfx', [])
    if (expressive and editing_cfg.get('allow_sfx', False) and request.audio_mode != 'silent'
            and payoff is not None and beats['audio_onset'] < 0.06
            and (category in CATEGORY_SFX_PREFERENCE)):
        sfx_kind = _choose_sfx(category, allowed_sfx, recent_sfx)
        if sfx_kind:
            sfx_dur = PROCEDURAL_SOUNDS[sfx_kind][0] / 1000.0
            sfx_start = round(_clamp(payoff, 0.05, max(0.05, duration - sfx_dur - 0.05)), 3)
            if sfx_start + sfx_dur <= duration:
                # Calibrate subtle gain: quieter if there is moderate background audio.
                gain = 0.14 if beats['audio_onset'] >= 0.02 else 0.18
                sounds.append({'kind': sfx_kind, 'start': sfx_start, 'gain': gain})
                decisions.append({
                    'scene_id': sid,
                    'effect_type': f'sfx:{sfx_kind}',
                    'start': sfx_start,
                    'end': round(sfx_start + sfx_dur, 3),
                    'evidence': f'confirmed {category} with low original audio onset ({beats["audio_onset"]:.3f})',
                    'purpose': 'Accentuate quiet visual payoff without overpowering original dialogue or reactions.',
                    'confidence': 0.76,
                })

    if effects:
        result['effects'] = effects
    if sounds:
        result['sounds'] = sounds
    if not decisions:
        decisions.append({
            'scene_id': sid,
            'effect_type': 'restraint_natural_scene',
            'start': 0.0,
            'end': round(duration, 3),
            'evidence': f'category={category}, intensity={intensity}',
            'purpose': 'Scene plays cleanly without additional effects; preserved original timing and reactions.',
            'confidence': 0.9,
        })
    result['edit_decisions'] = decisions
    history.append({'scene_id': sid, 'spatial_kind': spatial_kind, 'temporal_kind': temporal_kind, 'sfx_kind': sfx_kind})
    return result


def choose_transition(previous_candidate, current_candidate, request, profile=None):
    """Choose context-aware transitions for adjacent Longs scenes instead of one mechanical default."""
    if current_candidate.get('transition'):
        return current_candidate['transition'], current_candidate.get('transition_duration')
    if request.mode != 'longs' or previous_candidate is None:
        return request.transition, None
    profile = profile or resolve_spec(request)
    policy = profile.get('transitions', {})
    prev_event = previous_candidate.get('narrative_event') or {}
    curr_event = current_candidate.get('narrative_event') or {}
    prev_theme = prev_event.get('theme')
    curr_theme = curr_event.get('theme')
    prev_source = previous_candidate.get('source_id')
    curr_source = current_candidate.get('source_id')
    curr_dur = float(current_candidate['end_seconds']) - float(current_candidate['start_seconds'])
    prev_dur = float(previous_candidate['end_seconds']) - float(previous_candidate['start_seconds'])
    cf_sec = float(policy.get('crossfade_seconds', 0.45))

    # Avoid crossfading very short scenes where overlap distorts comedic timing.
    can_crossfade = prev_dur >= 4.0 and curr_dur >= 4.0 and not request.silence_removal

    if prev_theme and curr_theme and prev_theme != curr_theme:
        chosen = policy.get('theme_shift', 'crossfade')
    elif prev_source and curr_source and prev_source != curr_source:
        chosen = policy.get('source_shift', 'cut')
    else:
        chosen = policy.get('same_theme', 'cut')

    if chosen == 'crossfade' and not can_crossfade:
        chosen = 'fade' if curr_dur >= 2.5 else 'cut'
    if chosen == 'crossfade':
        return 'crossfade', cf_sec
    if chosen == 'fade':
        return 'fade', min(0.25, curr_dur / 6.0)
    return 'cut', None
