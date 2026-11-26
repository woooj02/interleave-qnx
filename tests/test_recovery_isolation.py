"""Reference relations over analytical observations; no native execution."""
from copy import deepcopy
from interleave.recovery import assess
from test_recovery_semantics import observation, policy, rules


def isolated(mode="fresh-events", delivery="exactly-once", ordering="in-order"):
    contract = policy(mode, delivery, ordering)
    contract["flows"][0]["isolated"] = True
    return contract


def test_unrelated_receiver_cannot_hide_lost_work_by_advancing_its_subscription_fence():
    reference = observation((10, 11, 12), watermark=9)
    restarted = observation((12,), watermark=11)
    assert assess(reference, policy())["status"] == "clean"
    assert assess(restarted, policy())["status"] == "clean"
    result = assess(restarted, isolated(), reference)
    assert result["status"] == "violation"
    assert "isolated_subscription_fence_changed" in rules(result)
    assert "isolated_observable_output_changed" in rules(result)


def test_state_coalescing_and_opaque_session_labels_do_not_create_false_interference():
    reference = observation((11, 11, 12))
    recovered = observation((12,))
    recovered["publisher"]["sessions"][0]["session"] = "a-new-experiment-token"
    recovered["consumer"]["deliveries"][0]["session"] = "a-new-experiment-token"
    result = assess(recovered, isolated("latest-state"), reference)
    assert result["status"] == "clean"
    assert result["isolation"][0]["projection"] == "terminal-state"


def test_best_effort_subsets_and_allowed_event_duplicates_are_not_forced_equal():
    reference = observation((10, 11, 12), watermark=9)
    recovered = observation((12,), watermark=9)
    assert assess(recovered, isolated(delivery="at-most-once"), reference)["status"] == "clean"
    reference = observation((12,))
    recovered = observation((12, 12))
    assert assess(recovered, isolated(delivery="at-least-once"), reference)["status"] == "clean"


def test_a_different_input_workload_is_not_attributed_to_recovery():
    reference = observation((12,))
    recovered = observation((12,))
    recovered["publisher"]["publications"][-1]["value"] = {"changed": True}
    recovered["consumer"]["deliveries"][0]["value"] = {"changed": True}
    result = assess(recovered, isolated(), reference)
    assert result["status"] == "inconclusive" and not result["violations"]
    assert result["isolation"][0]["uncertainties"][0]["rule"] == "isolation_inputs_differ"


def test_uncertain_matching_fences_cannot_establish_session_continuity():
    reference = observation((12,))
    recovered = observation((12,))
    session = recovered["publisher"]["sessions"][0]
    del session["watermark"]
    session["fence"] = dict(lower=9, upper=11)
    # Latest state is valid at all those cuts; preserving the original cut is still unknown.
    result = assess(recovered, isolated("latest-state"), reference)
    assert result["status"] == "inconclusive" and not result["violations"]
    assert "isolated_fence_unresolved" in {u["rule"] for u in result["uncertainties"]}


def test_an_isolated_flow_needs_a_clean_reference_and_complete_capture():
    assert assess(observation((12,)), isolated())["status"] == "inconclusive"
    result = assess(observation((12,)), isolated(), observation())
    assert result["status"] == "inconclusive" and result["reference"]["local_status"] == "violation"
    recovered = observation((12,)); recovered["consumer"]["complete"] = False
    assert assess(recovered, isolated(), observation((12,)))["status"] == "inconclusive"


def test_source_incarnation_is_preserved_even_when_numeric_fences_match():
    reference = observation((12,))
    for row in list(reference["publisher"]["publications"]):
        other = dict(row, source_instance=8)
        reference["publisher"]["publications"].append(other)
    recovered = deepcopy(reference)
    recovered["publisher"]["sessions"][0]["source_instance"] = 8
    recovered["consumer"]["deliveries"][0]["source_instance"] = 8
    result = assess(recovered, isolated(delivery="at-most-once"), reference)
    assert "isolated_source_binding_changed" in rules(result)
