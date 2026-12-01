"""Revisit unresolved gameplay evidence without modifying the approved edit."""
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from . import config


EVIDENCE_FIELDS = ('visual_review_state', 'visual_review', 'analysis_model', 'source_frame_times',
                   'category', 'editorial_uncertainty', 'evidence', 'payoff_seconds', 'score', 'semantic_score')


def _candidate_key(candidate):
    return candidate.get('source_id') or 'source-1', candidate.get('start_seconds'), candidate.get('end_seconds')


def merge_evidence(result):
    retry = result.get('visual_reanalysis') or {}
    saved = {tuple(item['range']): item['evidence'] for item in retry.get('evidence', [])}
    for candidate in result.get('candidates', []):
        evidence = saved.get(_candidate_key(candidate))
        if evidence and unconfirmed(candidate):
            candidate.update(evidence)


def unconfirmed(candidate):
    return (candidate.get('semantic_score') is None and candidate.get('source_frame_times')
            and candidate.get('evidence', {}).get('score_components') is not None)


def available(request, result):
    return (bool(request.get('visual_model')) and (request.get('max_visual_model_calls', 4) or 0) > 0
            and not request.get('source', '').startswith('edit:')
            and result.get('analysis') in ('gameplay_signals', 'gameplay_narrative')
            and any(unconfirmed(item) for item in result.get('candidates', [])))


def active(result):
    retry = result.get('visual_reanalysis') or {}
    return retry.get('status') in ('queued', 'running')


def _review_times(candidate, offset):
    start = candidate['start_seconds'] + offset
    end = candidate['end_seconds'] + offset - .02
    times = sorted({second for second in candidate['source_frame_times'] if start <= second <= end})
    if len(times) >= 3:
        return [times[0], times[len(times) // 2], times[-1]]
    return [round(start + fraction * (end - start), 3) for fraction in (.2, .5, .8)]


def run(job, request, progress, update, rank_gameplay):
    from . import stage_cache
    from .visual_review import review_candidates

    result = job['result']
    retry = result['visual_reanalysis']
    candidates = result.get('candidates', [])
    pending = [(index, item) for index, item in enumerate(candidates) if unconfirmed(item)]
    sources = {item.source_id: (item.source, item.start) for item in request.sources} or {
        'source-1': (request.source, request.start),
    }
    groups = defaultdict(list)
    settings = {}
    skipped = 0
    for index, candidate in pending:
        source_id = candidate.get('source_id') or 'source-1'
        if source_id not in sources:
            skipped += 1
            continue
        source, start = sources[source_id]
        source_record = result.get('sources', {}).get(source_id) or {}
        metadata = source_record.get('metadata') or result.get('source') or {}
        resolution = source_record.get('resolution') or result.get('actual_resolution') or 480
        review_resolution = max((r for r in metadata.get('resolutions', []) if r <= min(resolution, 480)), default=resolution)
        if source.startswith('upload:'):
            try:
                identity = stage_cache.source_identity(source)
            except (OSError, ValueError):
                identity = None
            if identity is None or (metadata.get('local_identity') and metadata['local_identity'] != identity):
                skipped += 1
                continue
        retry_candidate = deepcopy(candidate)
        retry_candidate['source_id'] = source_id
        retry_candidate['source_offset'] = candidate.get('source_offset', start)
        retry_candidate['source_frame_times'] = _review_times(candidate, retry_candidate['source_offset'])
        retry_candidate.setdefault('event_seconds', (candidate['start_seconds'] + candidate['end_seconds']) / 2)
        groups[source_id].append((index, retry_candidate))
        settings[source_id] = (source, review_resolution, resolution)

    progress.limit_models(request, {})
    # The review runs alongside a READY or REVIEW job and must not reset its state or progress.
    progress.update = lambda _state=None, stage_update=None, **_ignored: update(stage_update=stage_update)
    progress.begin('visual_reanalysis', operation=f'visual-reanalysis-{retry["attempt"]}')
    confirmed = 0
    saved = list(retry.get('evidence', []))
    with TemporaryDirectory(prefix='visual-reanalysis-', dir=config.SCRATCH) as folder:
        review_candidates([([item for _, item in indexed], *settings[source_id][:2], Path(folder))
                           for source_id, indexed in groups.items()], request, progress)
    for source_id, indexed in groups.items():
        rank_gameplay([item for _, item in indexed], request, settings[source_id][2])
        for index, item in indexed:
            if item.get('semantic_score') is not None:
                saved.append({'range': _candidate_key(candidates[index]),
                              'evidence': {key: item[key] for key in EVIDENCE_FIELDS if key in item}})
                confirmed += 1
    progress.done()
    update(job['state'], result={'visual_reanalysis': {
        **retry, 'status': 'completed' if confirmed == len(pending) else 'incomplete',
        'confirmed': confirmed, 'pending': len(pending), 'source_unavailable': skipped,
        'evidence': saved,
    }})
