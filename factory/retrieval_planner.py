"""Cost-based media retrieval planner that avoids repeated remote extraction for dense intervals."""
from pathlib import Path
import math


DEFAULT_MERGE_GAP_SECONDS = 15.0
DEFAULT_MAX_BLOCK_SECONDS = 300.0
FULL_ACQUISITION_DENSITY_THRESHOLD = 0.72
FULL_ACQUISITION_MAX_DURATION_SECONDS = 1800.0
ESTIMATED_BYTES_PER_SECOND = {
    480: 320_000,
    720: 650_000,
    1080: 1_250_000,
}


def _union_duration(intervals):
    if not intervals:
        return 0.0
    ordered = sorted((float(a), float(b)) for a, b in intervals if float(b) > float(a))
    if not ordered:
        return 0.0
    total = 0.0
    cur_a, cur_b = ordered[0]
    for a, b in ordered[1:]:
        if a <= cur_b:
            cur_b = max(cur_b, b)
        else:
            total += cur_b - cur_a
            cur_a, cur_b = a, b
    return total + (cur_b - cur_a)


def plan_retrieval(
    source,
    source_duration,
    intervals,
    *,
    is_local=False,
    resolution=720,
    free_disk_bytes=None,
    merge_gap_seconds=DEFAULT_MERGE_GAP_SECONDS,
    max_block_seconds=DEFAULT_MAX_BLOCK_SECONDS,
):
    """Select an efficient, bounded acquisition plan for a list of (start, end) intervals.

    Returns a serializable dict describing strategy, coalesced blocks, member mapping,
    coverage density, and estimated savings over independent ranged downloads.
    """
    normalized = []
    for index, pair in enumerate(intervals):
        start, end = float(pair[0]), float(pair[1])
        if end <= start:
            continue
        normalized.append((index, max(0.0, start), min(float(source_duration or end), end)))

    if not normalized:
        return {
            'strategy': 'none',
            'reason': 'No intervals requested',
            'interval_count': 0,
            'block_count': 0,
            'covered_seconds': 0.0,
            'span_seconds': 0.0,
            'density': 0.0,
            'estimated_savings_pct': 0.0,
            'blocks': [],
        }

    covered = _union_duration([(a, b) for _, a, b in normalized])
    min_start = min(a for _, a, _ in normalized)
    max_end = max(b for _, _, b in normalized)
    span = max(0.001, max_end - min_start)
    density = round(min(1.0, covered / span), 4)
    bps = ESTIMATED_BYTES_PER_SECOND.get(resolution if isinstance(resolution, int) else 720, 650_000)
    estimated_span_bytes = int(span * bps)
    disk_safe_full = (
        free_disk_bytes is None
        or free_disk_bytes > max(512 * 1024**2, estimated_span_bytes * 3)
    )

    if is_local:
        blocks = [
            {'block_id': f'local-{idx}', 'start': a, 'end': b, 'member_indices': [idx]}
            for idx, a, b in normalized
        ]
        return {
            'strategy': 'local_direct',
            'reason': 'Source is already available locally; slicing directly without remote download.',
            'interval_count': len(normalized),
            'block_count': 0,
            'covered_seconds': round(covered, 3),
            'span_seconds': round(span, 3),
            'density': density,
            'estimated_savings_pct': 100.0,
            'blocks': blocks,
        }

    # Sort by start time for clustering/coalescing while preserving original member indices.
    ordered = sorted(normalized, key=lambda item: (item[1], item[2]))

    # Case 1: High density across a bounded span (e.g. 20-min Story split into 30 parts) -> bounded blocks or full span.
    if (len(ordered) >= 4 and density >= FULL_ACQUISITION_DENSITY_THRESHOLD
            and span <= FULL_ACQUISITION_MAX_DURATION_SECONDS and disk_safe_full):
        # Partition into bounded blocks (max 300s each) so memory/disk spikes stay predictable
        # and each block can still be retried/cached independently on failure.
        blocks = []
        current_start = ordered[0][1]
        current_end = ordered[0][2]
        members = [ordered[0][0]]
        for idx, a, b in ordered[1:]:
            proposed_end = max(current_end, b)
            if (a - current_end <= merge_gap_seconds) and (proposed_end - current_start <= max_block_seconds):
                current_end = proposed_end
                members.append(idx)
            else:
                blocks.append({
                    'block_id': f'block-{len(blocks) + 1}',
                    'start': round(current_start, 3),
                    'end': round(current_end, 3),
                    'member_indices': members,
                })
                current_start, current_end, members = a, b, [idx]
        blocks.append({
            'block_id': f'block-{len(blocks) + 1}',
            'start': round(current_start, 3),
            'end': round(current_end, 3),
            'member_indices': members,
        })
        strategy = 'full_bounded_acquisition' if len(blocks) == 1 else 'coalesced_blocks'
        savings = round(max(0.0, (1.0 - len(blocks) / len(ordered)) * 100.0), 1)
        return {
            'strategy': strategy,
            'reason': (
                f'Dense coverage ({density * 100:.0f}% across {span:.0f}s) with {len(ordered)} intervals; '
                f'coalesced into {len(blocks)} bounded block(s) instead of {len(ordered)} separate downloads.'
            ),
            'interval_count': len(ordered),
            'block_count': len(blocks),
            'covered_seconds': round(covered, 3),
            'span_seconds': round(span, 3),
            'density': density,
            'estimated_savings_pct': savings,
            'blocks': blocks,
        }

    # Case 2: Cluster adjacent/overlapping intervals into coalesced blocks when beneficial.
    if len(ordered) >= 2:
        blocks = []
        current_start = ordered[0][1]
        current_end = ordered[0][2]
        members = [ordered[0][0]]
        for idx, a, b in ordered[1:]:
            proposed_end = max(current_end, b)
            if (a - current_end <= merge_gap_seconds) and (proposed_end - current_start <= max_block_seconds):
                current_end = proposed_end
                members.append(idx)
            else:
                blocks.append({
                    'block_id': f'block-{len(blocks) + 1}',
                    'start': round(current_start, 3),
                    'end': round(current_end, 3),
                    'member_indices': members,
                })
                current_start, current_end, members = a, b, [idx]
        blocks.append({
            'block_id': f'block-{len(blocks) + 1}',
            'start': round(current_start, 3),
            'end': round(current_end, 3),
            'member_indices': members,
        })
        if len(blocks) < len(ordered):
            savings = round(max(0.0, (1.0 - len(blocks) / len(ordered)) * 100.0), 1)
            return {
                'strategy': 'coalesced_blocks',
                'reason': f'Merged adjacent intervals into {len(blocks)} bounded blocks (from {len(ordered)} intervals).',
                'interval_count': len(ordered),
                'block_count': len(blocks),
                'covered_seconds': round(covered, 3),
                'span_seconds': round(span, 3),
                'density': density,
                'estimated_savings_pct': savings,
                'blocks': blocks,
            }

    # Case 3: Sparse intervals -> independent ranged downloads.
    blocks = [
        {'block_id': f'range-{i + 1}', 'start': round(a, 3), 'end': round(b, 3), 'member_indices': [idx]}
        for i, (idx, a, b) in enumerate(ordered)
    ]
    return {
        'strategy': 'independent_ranges',
        'reason': f'Sparse coverage ({density * 100:.0f}%); independent ranged extraction avoids transferring unneeded video.',
        'interval_count': len(ordered),
        'block_count': len(blocks),
        'covered_seconds': round(covered, 3),
        'span_seconds': round(span, 3),
        'density': density,
        'estimated_savings_pct': 0.0,
        'blocks': blocks,
    }


def extract_local_interval(block_path, block_start, interval_start, interval_end, target_path, ffmpeg_bin, run_fn, tick=lambda *_: None):
    """Fast local slice from a downloaded bounded block without re-downloading over the network."""
    rel_start = max(0.0, float(interval_start) - float(block_start))
    duration = max(0.1, float(interval_end) - float(interval_start))
    temporary = Path(target_path).with_suffix('.slicing.mp4')
    try:
        # Re-encode keyframes cleanly at cut boundaries with fast ultrafast/copy-safe settings
        # so downstream timeline alignment stays exact within 100 ms.
        args = [
            ffmpeg_bin, '-y', '-hide_banner', '-loglevel', 'error',
            '-ss', f'{rel_start:.3f}', '-i', str(block_path),
            '-t', f'{duration:.3f}',
            '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18',
            '-c:a', 'aac', '-b:a', '192k', '-ar', '48000',
            '-movflags', '+faststart', '-threads', '2', str(temporary),
        ]
        run_fn(args, tick, duration)
        temporary.replace(target_path)
    finally:
        temporary.unlink(missing_ok=True)
    return Path(target_path)
