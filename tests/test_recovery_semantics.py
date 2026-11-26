"""Finite analytical histories, not claims of native target execution."""
from copy import deepcopy
from itertools import combinations
import json
import pytest
from interleave.recovery import assess


def observation(delivered=(9, 10, 11, 12), watermark=11):
    def sample(n):
        return dict(stream="samples", source_instance=7, sequence=n, value={"value": n * 10})
    return dict(schema_version=1, kind="recovery-observation",
                publisher=dict(complete=True, publications=[sample(n) for n in (9, 10, 11, 12)], sessions=[
                    dict(stream="samples", consumer="reader", session=2, source_instance=7, watermark=watermark)]),
                consumer=dict(complete=True, deliveries=[dict(**sample(n), consumer="reader", session=2) for n in delivered]),
                provenance=dict(kind="analytical-test-data"))


def policy(mode="fresh-events", delivery="exactly-once", ordering="in-order"):
    flow = dict(stream="samples", consumer="reader", semantics=mode)
    if mode != "latest-state":
        flow.update(delivery=delivery, ordering=ordering)
    if mode == "buffered-events":
        flow["resume_after"] = dict(source_instance=7, sequence=8)
    return dict(schema_version=1, kind="recovery-contract", flows=[flow])


def rules(result):
    return {v["rule"] for v in result["violations"]}


def test_one_history_has_different_valid_meanings_without_changing_the_observed_data():
    history = observation()
    original = deepcopy(history)
    assert assess(history, policy())["status"] == "violation"
    assert assess(history, policy("latest-state"))["status"] == "violation"
    assert assess(history, policy("buffered-events"))["status"] == "clean"
    assert history == original
    fresh = observation((12,))
    assert assess(fresh, policy())["status"] == "clean"
    assert assess(fresh, policy("latest-state"))["status"] == "clean"
    assert "buffered_events_missing" in rules(assess(fresh, policy("buffered-events")))


def test_state_can_coalesce_and_repeat_but_must_finish_at_the_latest_version():
    assert assess(observation((11, 11, 12)), policy("latest-state"))["status"] == "clean"
    assert "latest_state_not_observed" in rules(assess(observation((11,)), policy("latest-state")))
    assert "sequence_reversed" in rules(assess(observation((12, 11, 12)), policy("latest-state")))


def test_delivery_guarantees_are_explicit_instead_of_assumed_from_event_labels():
    assert "duplicate_event" in rules(assess(observation((12, 12)), policy()))
    assert assess(observation((12, 12)), policy(delivery="at-least-once"))["status"] == "clean"
    history = observation((10, 12), watermark=9)
    assert assess(history, policy(delivery="at-most-once"))["status"] == "clean"
    assert assess(history, policy(delivery="exactly-once"))["status"] == "violation"
    del history["publisher"]["sessions"][0]["watermark"]
    history["publisher"]["sessions"][0]["fence"] = dict(lower=9, upper=11)
    assert assess(history, policy())["status"] == "violation"  # No single cut explains both 10 and missing 11.


def test_uncertainty_is_not_converted_into_a_bug_or_a_clean_result():
    history = observation((12,))
    session = history["publisher"]["sessions"][0]
    del session["watermark"]
    session["fence"] = dict(lower=9, upper=11)
    result = assess(history, policy())
    assert result["status"] == "inconclusive" and not result["violations"]
    assert result["flows"][0]["consistent_fence"] == dict(lower=11, upper=11)
    assert assess(history, policy(delivery="at-most-once"))["status"] == "clean"


def test_a_collective_contradiction_has_a_checkable_two_fact_explanation():
    history = observation((10, 12))
    session = history["publisher"]["sessions"][0]
    del session["watermark"]
    session["fence"] = dict(lower=9, upper=11)
    result = assess(history, policy())
    core = next(v["contradiction"] for v in result["violations"] if v["rule"] == "no_consistent_session_fence")
    assert core[0]["sequence"] == 11 and core[1]["sequence"] == 10
    assert core[0]["boundary"] > core[1]["boundary"]


def test_direct_stale_delivery_and_missing_required_traffic_have_distinct_predicates():
    stale = assess(observation((9, 10, 11, 12)), policy())
    missing = assess(observation((12,), watermark=9), policy())
    assert stale["violations"][0]["rule"] == "pre_fence_delivery"
    assert "required_event_missing" not in rules(stale)
    assert missing["violations"][0]["rule"] == "required_event_missing"
    assert "pre_fence_delivery" not in rules(missing)
    # The interval contradiction remains useful, but cannot collapse these
    # two independently actionable failures into one reduction/replay target.
    assert "no_consistent_session_fence" in rules(stale) & rules(missing)


@pytest.mark.parametrize("mode", ["fresh-events", "latest-state"])
@pytest.mark.parametrize("delivery", ["at-most-once", "exactly-once"])
def test_interval_results_match_independent_enumeration_of_small_fences(mode, delivery):
    # Direct policy definitions for each possible fence, independent of the interval solver.
    for count in range(1, 5):
        for indices in combinations((9, 10, 11, 12), count):
            history = observation(indices)
            session = history["publisher"]["sessions"][0]
            del session["watermark"]
            session["fence"] = dict(lower=9, upper=11)
            acceptable = []
            for boundary in (9, 10, 11):
                if mode == "latest-state":
                    valid = min(indices) >= boundary and indices[-1] == 12
                else:
                    valid = min(indices) > boundary and (delivery == "at-most-once" or
                            set(indices) == {n for n in (9, 10, 11, 12) if n > boundary})
                acceptable.append(valid)
            expected = "clean" if all(acceptable) else "violation" if not any(acceptable) else "inconclusive"
            assert assess(history, policy(mode, delivery))["status"] == expected, (mode, delivery, indices)


@pytest.mark.parametrize("section", ["publisher", "consumer"])
def test_an_unfinished_observer_never_produces_a_clean_result(section):
    history = observation((12,))
    history[section]["complete"] = False
    assert assess(history, policy())["status"] == "inconclusive"
    history["consumer"]["deliveries"] = observation((9,))["consumer"]["deliveries"]
    assert assess(history, policy())["status"] == "violation"  # This stale delivery is already definite.


def test_empty_and_unconfigured_receivers_do_not_pass_silently():
    assert assess(observation(()), policy())["status"] == "violation"
    history = observation((12,))
    row = deepcopy(history["publisher"]["sessions"][0]); row["consumer"] = "unconfigured"
    history["publisher"]["sessions"].append(row)
    assert assess(history, policy())["status"] == "inconclusive"


def test_wrong_incarnation_and_changed_payload_are_separate_semantic_failures():
    history = observation((12,)); history["consumer"]["deliveries"][0]["source_instance"] = 8
    assert "wrong_source_instance" in rules(assess(history, policy()))
    history = observation((12,)); history["consumer"]["deliveries"][0]["value"] = True
    assert "payload_changed" in rules(assess(history, policy()))


@pytest.mark.parametrize("change", ["bool_sequence", "duplicate_commit", "bool_schema", "ambiguous_sessions"])
def test_malformed_observations_are_rejected_instead_of_given_a_contract_verdict(change):
    history = observation((12,))
    if change == "bool_sequence": history["consumer"]["deliveries"][0]["sequence"] = True
    if change == "bool_schema": history["schema_version"] = True
    if change == "duplicate_commit": history["publisher"]["publications"].append(history["publisher"]["publications"][0])
    if change == "ambiguous_sessions": history["publisher"]["sessions"].append(history["publisher"]["sessions"][0])
    with pytest.raises(ValueError): assess(history, policy())


def test_maximum_sequence_and_before_first_fence_are_not_confused_with_unknown_bounds():
    maximum = (1 << 64) - 1
    history = observation((12,))
    history["publisher"]["publications"] = [dict(stream="samples", source_instance=7, sequence=maximum, value=1)]
    history["consumer"]["deliveries"] = [dict(stream="samples", consumer="reader", session=2, source_instance=7, sequence=maximum, value=1)]
    history["publisher"]["sessions"][0]["watermark"] = maximum
    result = assess(history, policy("latest-state"))
    assert result["status"] == "clean" and result["flows"][0]["publisher_fence"]["upper"] == maximum
    history["publisher"]["sessions"][0]["watermark"] = None
    assert assess(history, policy())["status"] == "clean"


def test_public_cli_checks_contracts_and_preserves_old_output(tmp_path, capsys):
    from interleave.cli import main
    data, spec, output = tmp_path/"observations.json", tmp_path/"contract.json", tmp_path/"result"
    data.write_text(json.dumps(observation((12,))))
    spec.write_text(json.dumps(policy()))
    args = ["recovery-check", str(data), "--contract", str(spec), "--output", str(output)]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "clean"
    saved = (output/"recovery.json").read_bytes()
    assert main(args) == 2
    assert (output/"recovery.json").read_bytes() == saved
    data.write_text('{"schema_version":1,"schema_version":1}')
    assert main([*args[:-1], str(tmp_path/"invalid")]) == 2
