from itertools import combinations
from pathlib import Path
import subprocess

import pytest

from interleave.contracts import violations
from interleave.engine import Campaign, LocalBackend, explore, reduce_failure

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def backend():
    assert (ROOT / "build/interleave-trial-before").exists(), "Build the C++ scenarios first"
    return LocalBackend(ROOT / "build")


@pytest.mark.parametrize("scenario", ["gateway", "registry"])
def test_search_finds_failure_only_after_complete_zero_bound(scenario, backend):
    result = explore(Campaign(scenario, "faulty"), backend)
    assert result["status"] == "failure"
    assert result["levels"][0]["status"] == "complete"
    assert result["failure"]["bound"] == 1
    assert result["search_necessity_gate"] is True
    assert result["failure"]["trial"]["platform"] == "host-threaded"


@pytest.mark.parametrize("scenario", ["gateway", "registry"])
def test_repaired_compiled_case_passes_complete_declared_search(scenario, backend):
    result = explore(Campaign(scenario, "fixed"), backend)
    assert result["status"] == "clean_within_bounds"
    assert all(level["status"] == "complete" for level in result["levels"])


def test_registry_coverage_matches_independent_combinatorial_count(backend):
    # Two actors have three checkpoints each. Enumerate all C(6,3) orders
    # independently of the prefix engine and count only switches from a caller
    # with checkpoints remaining. This catches omitted search branches.
    costs = []
    for first_positions in combinations(range(6), 3):
        order = [0 if i in first_positions else 1 for i in range(6)]
        remaining = [3, 3]
        previous = None
        cost = 0
        for actor in order:
            if previous is not None and actor != previous and remaining[previous]:
                cost += 1
            remaining[actor] -= 1
            previous = actor
        costs.append(cost)
    result = explore(Campaign("registry", "fixed"), backend)
    for level in result["levels"]:
        assert level["valid_orders"] == sum(cost <= level["preemption_bound"] for cost in costs)


def test_budget_exhaustion_does_not_establish_a_clean_lower_bound(backend):
    result = explore(Campaign("registry", "faulty", max_trials=1), backend)
    assert result["status"] == "inconclusive"
    assert result["levels"][0]["status"] == "budget_exhausted"
    assert not result.get("search_necessity_gate")


def test_depth_limit_is_inconclusive_not_contract_success(backend):
    result = explore(Campaign("gateway", "fixed", max_grants=1), backend)
    assert result["status"] == "inconclusive"
    assert result["levels"][0]["status"] == "depth_exhausted"


def test_reduction_keeps_real_grant_counts_and_reproduces(backend):
    campaign = Campaign("gateway", "faulty")
    failure = explore(campaign, backend)["failure"]
    reduced = reduce_failure(campaign, backend, failure)
    assert reduced["after"]["constraints"] < reduced["before"]["constraints"]
    assert reduced["after"]["executed_grants"] == len(reduced["trial"]["decisions"])
    replay = backend.run(campaign, failure["bound"], reduced["constraints"])
    assert reduced["failure_rule"] in {x["rule"] for x in violations(replay)}


def test_invalid_schedule_is_not_a_clean_execution(backend):
    trial = backend.run(Campaign("gateway", "fixed"), 0, {0: 1})
    assert trial["status"] == "invalid_schedule"


def test_replay_cannot_exceed_declared_bounds(backend):
    with pytest.raises(ValueError, match="bound"):
        backend.run(Campaign("registry", "fixed", max_preemptions=0), 1, {})
    with pytest.raises(ValueError, match="constraint"):
        backend.run(Campaign("registry", "fixed"), 0, {0: True})


def test_freshness_is_strict_and_payload_oracle_is_separate():
    trial = {"scenario": "gateway", "status": "complete", "observations": {
        "publisher_boundary": {"source_instance": 7, "sequence": 10},
        "publications": [{"source_instance": 7, "sequence": 10, "value": 20},
                         {"source_instance": 7, "sequence": 11, "value": 80}],
        "consumer_samples": [{"source_instance": 7, "sequence": 10, "value": 20},
                             {"source_instance": 7, "sequence": 11, "value": 80}]}}
    rules = {x["rule"] for x in violations(trial)}
    assert "freshness" in rules
    assert "payload_identity" not in rules  # Old data can have intact bytes.
    assert "fresh_progress" not in rules
    trial["observations"]["consumer_samples"] = []
    assert "fresh_progress" in {x["rule"] for x in violations(trial)}


def test_missing_publisher_boundary_record_is_an_oracle_error():
    trial = {"scenario": "gateway", "status": "complete", "observations": {
        "publisher_boundary": {"source_instance": 7, "sequence": 10},
        "publications": [], "consumer_samples": []}}
    with pytest.raises(ValueError, match="boundary"):
        violations(trial)


@pytest.mark.parametrize("change", [{"surprise": 1}, {"bounds": {"typo": 2}},
                                  {"bounds": {"max_preemptions": True}},
                                  {"bounds": {"max_preemptions": 3}}])
def test_campaign_rejects_unknown_or_invalid_options(change):
    value = {"schema_version": 1, "scenario": "gateway", "variant": "faulty"} | change
    with pytest.raises(ValueError):
        Campaign.from_dict(value)


@pytest.mark.parametrize("constraints,expected", [
    ({}, [0, 0, 0, 1, 1, 1]),
    ({0: 1}, [1, 1, 1, 0, 0, 0]),
    ({2: 1}, [0, 0, 1, 1, 1, 0]),
])
def test_completion_policy_has_stable_recorded_orders(constraints, expected, backend):
    for _ in range(3):
        trial = backend.run(Campaign("registry", "fixed"), 1, constraints)
        assert trial["status"] == "complete"
        assert trial["completion_policy"] == "continue_enabled_else_lowest_v1"
        assert [decision["actor"] for decision in trial["decisions"]] == expected
        assert [decision["selection"] for decision in trial["decisions"]] == [
            "constraint" if index in constraints else "completion_policy" for index in range(6)]


def test_timeout_retains_replay_identity(backend, monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])
    monkeypatch.setattr("interleave.engine.subprocess.run", timeout)
    campaign = Campaign("registry", "faulty")
    trial = backend.run(campaign, 1, {})
    assert trial["status"] == "trial_timeout"
    assert trial["runner_sha256"] == backend.fingerprint(campaign)
    assert trial["completion_policy"] == backend.completion_policy


@pytest.mark.parametrize("change", [
    {"schema_version": True}, {"faults": {"typo": [0]}},
    {"faults": {"restart_placements": [0, 0]}}, {"faults": {"restart_placements": [True]}},
    {"bounds": {"max_restarts": 2}}, {"contract": "arbitrary-assumption"},
])
def test_campaign_rejects_unsupported_faults_and_contracts(change):
    value = {"schema_version": 1, "scenario": "gateway", "variant": "faulty"} | change
    with pytest.raises(ValueError):
        Campaign.from_dict(value)


def test_contract_classifies_each_session_against_publisher_capture():
    publications = [{"source_instance": 7, "sequence": i, "value": i * 10} for i in (9, 10, 11, 12)]
    boundaries = [{"gateway_session": 1, "source_instance": 7, "sequence": 9},
                  {"gateway_session": 2, "source_instance": 7, "sequence": 11}]
    trial = {"status": "complete", "scenario": "gateway", "observations": {
        "publications": publications, "publisher_boundaries": boundaries, "publisher_boundary": boundaries[1],
        "consumer_samples": [{"gateway_session": 1, "source_instance": 7, "sequence": 10, "value": 100},
                             {"gateway_session": 2, "source_instance": 7, "sequence": 12, "value": 120}]}}
    assert violations(trial) == []
    trial["observations"]["consumer_samples"].append(
        {"gateway_session": 2, "source_instance": 7, "sequence": 11, "value": 110})
    issues = violations(trial)
    assert len(issues) == 1 and issues[0]["rule"] == "freshness"
    assert issues[0]["gateway_session"] == 2
    trial["observations"]["publications"].append({"source_instance": 7, "sequence": 12, "value": 999})
    with pytest.raises(ValueError, match="Conflicting publisher"):
        violations(trial)

