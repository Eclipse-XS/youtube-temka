import pytest

from verification.factory10.development_pilot import story_covers_window


@pytest.mark.parametrize(('parts', 'passes'), [
    ([(0, 5.25, 1), (4.75, 10, 2)], True),
    ([(0, 5, 1), (5.5, 10, 2)], False),
    ([(0, 5.25, 2), (4.75, 10, 1)], False),
    ([(0, 5.25, 1), (4.75, 9, 2)], False),
])
def test_story_pilot_requires_coverage_overlap_and_part_order(parts, passes):
    candidates = [{'start_seconds': start, 'end_seconds': end, 'part': part}
                  for start, end, part in parts]
    assert story_covers_window(candidates, {'start': 8, 'end': 18}, 2, .5) is passes
