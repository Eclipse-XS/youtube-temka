import pytest

from verification.factory10.accept_release import held_out_requirements


@pytest.mark.parametrize(('budgets', 'expected_capacity'), [((5, 5), 10), ((20, 6), 16), ((10, 16), None)])
def test_held_out_short_budgets_must_be_able_to_reach_recall_target(budgets, expected_capacity):
    sources = {'recording': {'game': 'GTA V', 'session': 'gameplay'}}
    jobs = [
        {'kind': 'shorts', 'k': budget, 'windows': [{'source': 'recording', 'start': start, 'end': start + 120}]}
        for start, budget in zip((0, 120), budgets, strict=True)
    ]
    events = []
    for window_start, event_count in ((0, 10), (120, 20)):
        for index in range(event_count):
            start = window_start + 4 * index
            events.append({
                'id': f'event-{start}', 'source': 'recording', 'category': 'npc_behavior',
                'original_timestamp': start + 1, 'setup': [start, start + 1],
                'trigger': start + 1, 'essential': [start + 1, start + 2],
                'payoff': [start + 2, start + 3], 'description': 'Annotated character action',
                'speech_necessary': False, 'reframing_risk': False,
                'low_motion_or_silent': False, 'delayed_payoff': False,
            })

    _, _, missing = held_out_requirements({'positive_events': events, 'negative_examples': []}, sources, jobs)

    capacity_failures = [requirement for requirement in missing if requirement.startswith('frozen Shorts K')]
    if expected_capacity is None:
        assert not capacity_failures
    else:
        assert capacity_failures == [
            f'frozen Shorts K can match at most {expected_capacity} of 30 events across scan ranges; '
            '85% recall requires 26 matches',
        ]
