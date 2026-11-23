from copy import deepcopy

import pytest

from interleave.contracts import violations
from interleave.engine import evaluate


def gateway():
    return {"scenario": "gateway", "status": "complete", "observations": {
        "publisher_boundary": {"source_instance": 7, "sequence": 11, "gateway_session": 2},
        "publisher_boundaries": [{"source_instance": 7, "sequence": 9, "gateway_session": 1},
                                 {"source_instance": 7, "sequence": 11, "gateway_session": 2}],
        "publications": [{"source_instance": 7, "sequence": n, "value": n * 10} for n in (9, 11, 12)],
        "consumer_samples": [{"source_instance": 7, "sequence": 12, "value": 120, "gateway_session": 2,
                              "processes_alive": True}]}}


@pytest.mark.parametrize("corruption", ["summary_conflict", "missing_session", "boolean_sequence", "float_payload",
                                      "missing_observations", "wrong_records", "health_integer", "capture_conflict"])
def test_invalid_oracle_data_is_inconclusive_instead_of_clean_or_a_gateway_bug(corruption):
    trial = gateway(); data = trial["observations"]
    if corruption == "summary_conflict": data["publisher_boundary"]["sequence"] = 999
    elif corruption == "missing_session": data["consumer_samples"][0].pop("gateway_session")
    elif corruption == "boolean_sequence": data["consumer_samples"][0]["sequence"] = True
    elif corruption == "float_payload": data["consumer_samples"][0]["value"] = 120.0
    elif corruption == "missing_observations": trial.pop("observations")
    elif corruption == "wrong_records": data["publications"] = {}
    elif corruption == "health_integer": data["consumer_samples"][0]["processes_alive"] = 1
    else:
        data["publisher_boundary"]["publisher_occurrence"] = 4
        data["publisher_boundaries"][1]["publisher_occurrence"] = 8
    assert evaluate(trial) == []
    assert trial["status"] == "oracle_error" and trial["execution_status"] == "complete"


@pytest.mark.parametrize("value", [None, False, -1, 1.0, 1 << 64])
def test_registry_invalid_counters_do_not_become_clean_or_reported_application_bugs(value):
    trial = {"status": "complete", "scenario": "registry", "observations": {"preparations": 1, "remaining_active_logs": value}}
    assert evaluate(trial) == [] and trial["status"] == "oracle_error"


def test_valid_contract_cases_preserve_the_actual_failure_classification():
    trial = gateway()
    assert violations(trial) == []
    stale = deepcopy(trial); stale["observations"]["consumer_samples"][0].update(sequence=11, value=110)
    assert {v["rule"] for v in violations(stale)} == {"freshness", "fresh_progress"}
    wrong_source = deepcopy(trial); wrong_source["observations"]["consumer_samples"][0]["source_instance"] = 8
    assert {v["rule"] for v in violations(wrong_source)} == {"freshness", "payload_identity", "fresh_progress"}


def test_signed_payloads_and_full_width_source_sequences_are_valid():
    trial = gateway(); data = trial["observations"]
    source = (1 << 64) - 1
    for record in data["publications"] + data["publisher_boundaries"] + data["consumer_samples"] + [data["publisher_boundary"]]:
        record["source_instance"] = source
    data["publications"][-1]["value"] = -(1 << 63)
    data["consumer_samples"][0]["value"] = -(1 << 63)
    assert violations(trial) == []


@pytest.mark.parametrize("missing", [True, False])
def test_missing_or_malformed_status_is_preserved_as_inconclusive(missing):
    trial = gateway()
    if missing:
        trial.pop("status")
    else:
        trial["status"] = True
    assert evaluate(trial) == [] and trial["status"] == "oracle_error"
