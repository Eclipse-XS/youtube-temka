"""Selection, source-balance allocation, and transcript assembly for multi-source long-form timelines."""
from collections import defaultdict

from .render_timeline import fingerprint


GAMEPLAY_THEMES = {
    'vehicle_crash': 'vehicles', 'stunt_fail': 'vehicles', 'police_chase_fail': 'vehicles',
    'physics_glitch': 'physics', 'animation_glitch': 'physics', 'ragdoll': 'physics',
    'unexpected_survival': 'survival', 'unexpected_death': 'survival', 'combat_fail': 'survival',
    'absurd_interaction': 'interactions', 'unexpected_collision': 'interactions',
    'visual_reaction': 'interactions', 'npc_behavior': 'interactions',
}


def gameplay_event(candidate):
    source = candidate['source_id']
    start, end = candidate['start_seconds'], candidate['end_seconds']
    offset = candidate.get('source_offset', 0)
    review = candidate.get('visual_review') or {}
    times = candidate.get('source_frame_times', [])
    supported = bool(review and not review['uncertain'] and len(times) >= 3)
    category = review['category'] if supported else 'unknown_event'
    beats = []
    trigger, payoff = candidate.get('event_seconds'), None
    if supported and review.get('trigger_frame'):
        trigger = times[review['trigger_frame'] - 1] - offset
    if supported and review.get('payoff_frame'):
        payoff = times[review['payoff_frame'] - 1] - offset
    if supported and review.get('setup') and trigger is not None and start < trigger and times[0] >= start + offset:
        beats.append({'type': 'setup', 'source_seconds': times[0], 'description': review['setup'],
                      'evidence': 'frame_observation'})
    if trigger is not None and start <= trigger < end:
        beats.append({'type': 'trigger', 'source_seconds': round(offset + trigger, 3),
                      'evidence': 'frame_observation' if supported else 'visual_activity'})
    if payoff is not None and trigger is not None and start <= trigger < payoff < end:
        beats.append({'type': 'payoff', 'source_seconds': round(offset + payoff, 3),
                      'description': review['observation'], 'evidence': 'frame_observation'})
    evidence = candidate.get('evidence', {})
    following = [point for point in evidence.get('follow_through_samples', [])
                 if trigger is not None and trigger < point < end]
    return {'id': fingerprint([source, start, end, offset])[:20], 'source_id': source,
            'source_start': start + offset, 'source_end': end + offset,
            'category': category, 'theme': GAMEPLAY_THEMES.get(category), 'beats': beats,
            'complete': {beat['type'] for beat in beats} == {'setup', 'trigger', 'payoff'},
            'editorial_uncertainty': 'model_hypothesis' if supported else 'visual_signal_only',
            'follow_through_source_seconds': [round(offset + point, 3) for point in following]}


def _source_targets(eligible_sources, available_by_source, priorities, target, balance_mode):
    """Compute per-source target durations according to the selected distribution strategy."""
    if not eligible_sources or target <= 0:
        return {}
    if balance_mode == 'proportional':
        total_avail = sum(available_by_source.get(s, 0.0) for s in eligible_sources)
        if total_avail > 0:
            return {s: target * (available_by_source.get(s, 0.0) / total_avail) for s in eligible_sources}
    if balance_mode == 'weighted':
        total_w = sum(max(0.1, float(priorities.get(s, 1.0))) for s in eligible_sources)
        if total_w > 0:
            return {s: target * (max(0.1, float(priorities.get(s, 1.0))) / total_w) for s in eligible_sources}
    # Balanced (default) and fallback equal allocation across eligible sources
    equal = target / len(eligible_sources)
    return {s: equal for s in eligible_sources}


def build_balance_report(groups, selected, target, source_preferences=None, balance_mode='balanced'):
    """Build transparent per-source contribution and ±20% tolerance audit."""
    available = defaultdict(float)
    qualified_count = defaultdict(int)
    priorities = {}
    for group in groups:
        for c in group:
            sid = c['source_id']
            available[sid] += max(0.0, float(c['end_seconds']) - float(c['start_seconds']))
            qualified_count[sid] += 1
            if sid not in priorities:
                pref = source_preferences.get(sid) if source_preferences else None
                priorities[sid] = getattr(pref, 'priority', c.get('source_priority', 1.0))
    selected_dur = defaultdict(float)
    selected_count = defaultdict(int)
    for c in selected:
        sid = c['source_id']
        selected_dur[sid] += max(0.0, float(c['end_seconds']) - float(c['start_seconds']))
        selected_count[sid] += 1
    eligible = sorted(available.keys())
    targets = _source_targets(eligible, available, priorities, target, balance_mode)
    total_selected = sum(selected_dur.values())
    per_source = {}
    for sid in eligible:
        tgt = targets.get(sid, 0.0)
        act = selected_dur.get(sid, 0.0)
        deviation_pct = round(((act - tgt) / tgt) * 100.0, 1) if tgt > 0 else 0.0
        within = (abs(deviation_pct) <= 20.0) if balance_mode in ('balanced', 'proportional', 'weighted') and tgt > 0 else True
        shortfall_reason = None
        if act < tgt * 0.8:
            if available[sid] < tgt * 0.8:
                shortfall_reason = 'Insufficient qualified material available from this source'
            elif source_preferences and source_preferences.get(sid) and source_preferences[sid].max_contribution and source_preferences[sid].max_contribution < tgt * 0.8:
                shortfall_reason = 'Capped by operator max_contribution limit'
            else:
                shortfall_reason = 'Discrete scene lengths or quality thresholds prevented closer match'
        per_source[sid] = {
            'available_seconds': round(available[sid], 3),
            'qualified_candidates': qualified_count[sid],
            'selected_candidates': selected_count[sid],
            'selected_seconds': round(act, 3),
            'target_seconds': round(tgt, 3),
            'actual_share': round(act / total_selected, 4) if total_selected > 0 else 0.0,
            'target_share': round(tgt / target, 4) if target > 0 else 0.0,
            'deviation_pct': deviation_pct,
            'within_tolerance': within,
            'shortfall_reason': shortfall_reason,
        }
    return {
        'mode': balance_mode,
        'target_duration': round(target, 3),
        'selected_duration': round(total_selected, 3),
        'all_within_tolerance': all(v['within_tolerance'] or v['shortfall_reason'] is not None for v in per_source.values()),
        'sources': per_source,
    }


def plan_gameplay(groups, count, target, source_preferences, *, balance_mode='balanced', card_seconds=0.0):
    """Sequence bounded, non-overlapping event windows using observed evidence and explicit source balance."""
    net_target = max(5.0, float(target) - float(card_seconds or 0.0))
    pool = []
    available_by_source = defaultdict(float)
    priorities = {}
    for group in groups:
        for candidate in group:
            event = gameplay_event(candidate)
            score = candidate.get('score', 0)
            if event['editorial_uncertainty'] == 'visual_signal_only' and score < 12:
                continue
            preferences = source_preferences[event['source_id']]
            if preferences.event_categories and event['category'] not in preferences.event_categories:
                continue
            length = candidate['end_seconds'] - candidate['start_seconds']
            preference_gap = (abs(length - preferences.preferred_event_duration) /
                              preferences.preferred_event_duration if preferences.preferred_event_duration else 0)
            quality = score + 12 * event['complete'] + 3 * preferences.priority - min(5, preference_gap * 5)
            pool.append((candidate, event, length, quality))
            available_by_source[event['source_id']] += length
            priorities[event['source_id']] = preferences.priority

    eligible_sources = sorted(available_by_source.keys())
    source_targets = _source_targets(eligible_sources, available_by_source, priorities, net_target, balance_mode)
    enforced_balance = balance_mode in ('balanced', 'proportional', 'weighted') and len(eligible_sources) > 1

    selected = []
    duration = 0.0
    contributions = defaultdict(float)
    ranges = defaultdict(list)
    while pool and len(selected) < count and duration < net_target * .95:
        previous = selected[-1][1] if selected else None

        def fit(option):
            candidate, event, length, _ = option
            source = event['source_id']
            recording = candidate.get('source_fingerprint', source)
            maximum = source_preferences[source].max_contribution
            return (duration + length <= net_target * 1.05 and
                    (maximum is None or contributions[source] + length <= maximum) and
                    all(event['source_end'] <= start or event['source_start'] >= end
                        for start, end in ranges[recording]))

        def rank(option):
            _, event, length, quality = option
            sid = event['source_id']
            theme_link = previous and event['theme'] and event['theme'] == previous['theme']
            new_source = previous and sid != previous['source_id']
            needed_per_scene = (net_target - duration) / max(1, count - len(selected))
            shortage_penalty = min(15, max(0, needed_per_scene - length) * .25)
            balance_adjustment = 0.0
            if enforced_balance:
                tgt = source_targets.get(sid, 0.0)
                if tgt > 0:
                    projected = contributions[sid] + length
                    deficit_ratio = (tgt - contributions[sid]) / tgt
                    if contributions[sid] < tgt:
                        balance_adjustment += min(36.0, deficit_ratio * 36.0)
                    elif projected > tgt * 1.08:
                        over = (projected - tgt * 1.08) / tgt
                        balance_adjustment -= min(60.0, 20.0 + over * 80.0)
            return (quality + balance_adjustment + 6 * bool(theme_link) + 5 * bool(new_source) - shortage_penalty,
                    event['complete'], -event['source_start'])

        def closes_with(first, second):
            if first is second or not net_target * .95 <= duration + first[2] + second[2] <= net_target * 1.05:
                return False
            first_candidate, first_event, first_length, _ = first
            second_candidate, second_event, second_length, _ = second
            first_source, second_source = first_event['source_id'], second_event['source_id']
            maximum = source_preferences[second_source].max_contribution
            if first_source == second_source and maximum is not None:
                if contributions[second_source] + first_length + second_length > maximum:
                    return False
            first_recording = first_candidate.get('source_fingerprint', first_source)
            second_recording = second_candidate.get('source_fingerprint', second_source)
            return (first_recording != second_recording or first_event['source_end'] <= second_event['source_start']
                    or second_event['source_end'] <= first_event['source_start'])

        pool = [option for option in pool if fit(option)]
        if not pool:
            break
        eligible = pool
        remaining = count - len(selected)
        if remaining <= 2:
            # Near the end, prefer an intact sequence that can reach the target.
            eligible = [option for option in pool if duration + option[2] >= net_target * .95 or
                        (remaining == 2 and any(closes_with(option, other) for other in pool))] or pool
        choice = max(eligible, key=rank)
        pool.remove(choice)
        candidate, event, length, _ = choice
        selected.append(choice)
        duration += length
        contributions[event['source_id']] += length
        recording = candidate.get('source_fingerprint', event['source_id'])
        ranges[recording].append((event['source_start'], event['source_end']))

    if balance_mode == 'chronological':
        selected.sort(key=lambda option: (option[1]['source_id'], option[1]['source_start']))
    elif len(selected) > 2:
        # Keep the cold open and source alternation, but tell each recording's
        # subsequent events in source order.
        slots = defaultdict(list)
        for index, (candidate, event, _, _) in enumerate(selected[1:], 1):
            slots[candidate.get('source_fingerprint', event['source_id'])].append(index)
        for positions in slots.values():
            ordered = sorted((selected[index] for index in positions), key=lambda option: option[1]['source_start'])
            for index, option in zip(positions, ordered):
                selected[index] = option
        latest_by_recording = {}
        for option in selected[1:]:
            candidate, event, _, _ = option
            latest_by_recording[candidate.get('source_fingerprint', event['source_id'])] = option
        ending = max(latest_by_recording.values(), key=lambda option: (option[1]['complete'], option[3]))
        if ending[3] > selected[-1][3] + 5:
            selected.remove(ending)
            selected.append(ending)
    scenes, chapters, output = [], [], []
    for index, (candidate, event, _, _) in enumerate(selected):
        role = 'cold_open' if index == 0 else 'closing_scene' if index == len(selected) - 1 else 'scene'
        theme = event['theme']
        if not chapters or chapters[-1]['theme'] != theme:
            chapters.append({'id': len(chapters) + 1, 'theme': theme, 'scene_ids': []})
        chapters[-1]['scene_ids'].append(event['id'])
        scenes.append({'id': event['id'], 'role': role, 'event': event, 'chapter': chapters[-1]['id']})
        output.append({**candidate, 'narrative_event': event, 'narrative_role': role})
    balance = build_balance_report(groups, output, net_target, source_preferences, balance_mode)
    return output, duration, {'scenes': scenes, 'chapters': chapters, 'source_contributions': dict(contributions),
                              'source_balance': balance, 'balance_mode': balance_mode,
                              'duration': round(duration, 3), 'target_duration': target}


def select(groups, count, target, *, balance_mode='balanced', card_seconds=0.0):
    net_target = max(5.0, float(target) - float(card_seconds or 0.0))
    ordered = [sorted(group, key=lambda c: -c.get('score', 0)) for group in groups if group]
    if not ordered:
        return [], 0.0
    available = {g[0]['source_id']: sum(c['end_seconds'] - c['start_seconds'] for c in g) for g in ordered}
    priorities = {g[0]['source_id']: g[0].get('source_priority', 1.0) for g in ordered}
    targets = _source_targets(list(available.keys()), available, priorities, net_target, balance_mode)

    selected = []
    duration = 0.0
    contributions = defaultdict(float)

    if balance_mode == 'quality_first':
        flat = sorted((c for g in ordered for c in g), key=lambda c: (-c.get('score', 0), c['start_seconds']))
        for candidate in flat:
            if len(selected) >= count or duration >= net_target * .95:
                break
            length = candidate['end_seconds'] - candidate['start_seconds']
            source = candidate['source_id']
            maximum = candidate.get('source_max_contribution')
            if duration + length <= net_target * 1.05 and (maximum is None or contributions[source] + length <= maximum):
                selected.append(candidate)
                duration += length
                contributions[source] += length
    elif balance_mode == 'chronological':
        flat = sorted((c for g in ordered for c in g), key=lambda c: (c['source_id'], c['start_seconds']))
        for candidate in flat:
            if len(selected) >= count or duration >= net_target * .95:
                break
            length = candidate['end_seconds'] - candidate['start_seconds']
            source = candidate['source_id']
            maximum = candidate.get('source_max_contribution')
            if duration + length <= net_target * 1.05 and (maximum is None or contributions[source] + length <= maximum):
                selected.append(candidate)
                duration += length
                contributions[source] += length
        return selected, duration
    else:
        # Balanced / Proportional / Weighted duration-aware allocation
        by_src = {g[0]['source_id']: list(g) for g in ordered}
        while len(selected) < count and duration < net_target * .95:
            # Pick the source with the largest relative duration deficit first
            candidates_order = sorted(
                (sid for sid, items in by_src.items() if items),
                key=lambda sid: (
                    (contributions[sid] / targets[sid]) if targets.get(sid, 0) > 0 else 1.0,
                    -priorities.get(sid, 1.0),
                    -by_src[sid][0].get('score', 0),
                ),
            )
            accepted = False
            for sid in candidates_order:
                group = by_src[sid]
                while group:
                    candidate = group.pop(0)
                    length = candidate['end_seconds'] - candidate['start_seconds']
                    maximum = candidate.get('source_max_contribution')
                    if duration + length <= net_target * 1.05 and (maximum is None or contributions[sid] + length <= maximum):
                        selected.append(candidate)
                        duration += length
                        contributions[sid] += length
                        accepted = True
                        break
                if accepted:
                    break
            if not accepted:
                break

    by_source = defaultdict(list)
    for candidate in selected:
        by_source[candidate['source_id']].append(candidate)
    groups_out = sorted(by_source.values(), key=lambda group: -max(c.get('score', 0) for c in group))
    return [c for group in groups_out for c in sorted(group, key=lambda c: c['start_seconds'])], duration


def append_transcript(output, transcript, start, end, position):
    shift = position - start
    if transcript.get('language') and output['language'] is None:
        output['language'] = transcript['language']
    for segment in transcript['segments']:
        if segment['end'] <= start or segment['start'] >= end:
            continue
        words = [{**word, 'start': max(start, word['start']) + shift,
                  'end': min(end, word['end']) + shift} for word in segment.get('words', [])
                 if word['end'] > start and word['start'] < end]
        output['segments'].append({**segment, 'start': max(start, segment['start']) + shift,
                                   'end': min(end, segment['end']) + shift,
                                   'text': ''.join(w['word'] for w in words) if words else segment['text'],
                                   'words': words})
