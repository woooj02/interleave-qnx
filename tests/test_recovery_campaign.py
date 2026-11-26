"""Analytical histories test policy changes, not target execution or native coverage."""
from interleave.recovery_cli import assess_campaign
from test_recovery_semantics import observation, policy


def windows(deliveries):
    return [(dict(trial_number=i, bound=0, restart_at=0), observation(rows))
            for i, rows in enumerate(deliveries, 1)]


def test_relaxing_a_contract_cannot_finish_an_early_terminated_search():
    data = windows([(9, 10, 11, 12)])
    result = assess_campaign(data, policy("buffered-events"), frontier_complete=False)
    assert result["counts"] == dict(clean=1, violation=0, inconclusive=0)
    assert result["status"] == "inconclusive"
    assert result["uncertainties"][0]["rule"] == "unexplored_native_frontier"


def test_a_counterexample_is_useful_even_when_other_orders_are_unexplored():
    result = assess_campaign(windows([(12,), (9, 10, 11, 12)]), policy(), frontier_complete=False)
    assert result["status"] == "violation" and result["counts"]["violation"] == 1
    assert result["trials"][1]["trial_number"] == 2
    assert result["native_frontier_complete"] is False


def test_only_a_complete_search_with_complete_observations_can_be_clean():
    data = windows([(12,), (12,)])
    assert assess_campaign(data, policy(), frontier_complete=True)["status"] == "clean"
    data[1][1]["consumer"]["complete"] = False
    assert assess_campaign(data, policy(), frontier_complete=True)["status"] == "inconclusive"
