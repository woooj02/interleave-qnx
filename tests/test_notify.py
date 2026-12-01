"""Resource-manager notification profile: campaign rules and the notified-delivery checker."""
import copy
from pathlib import Path

import pytest

from interleave.contracts import violations
from interleave.cli import load_campaign
from interleave.engine import Campaign, LocalBackend
from interleave.process_backend import ProcessBackend, session_key

ROOT = Path(__file__).resolve().parents[1]


def trial(outcome="ready_on_arm"):
    arm = outcome != "read_first"
    pulse = outcome == "pulse"
    lost = outcome == "lost"
    return {"status": "complete", "scenario": "notify", "platform": "qnx", "control_transport": "qnx-msgsend",
            "target": {"system": "QNX", "release": "8.0.0"}, "restarts": 0, "fault_decisions": [],
            "observations": {
                "publication": {"sequence": 1, "value": 4200},
                "resource_manager": {"writes": 1, "empty_reads": int(arm), "arm_requests": int(arm),
                                     "writes_before_arm": int(outcome in {"ready_on_arm", "lost"}),
                                     "arm_reported_input": outcome == "ready_on_arm", "pulses_triggered": int(pulse),
                                     "unread_at_end": lost},
                "reader": {"outcome": outcome, "pulse_received": pulse,
                           "sequence": 0 if lost else 1, "value": 0 if lost else 4200}}}


@pytest.mark.parametrize("outcome", ["read_first", "ready_on_arm", "pulse"])
def test_delivered_readings_pass(outcome):
    assert violations(trial(outcome)) == []


def test_lost_notification_is_reported():
    [issue] = violations(trial("lost"))
    assert issue["rule"] == "notified_delivery" and issue["writes_before_arm"] == 1
    assert "after the reading was stored" in issue["detail"]


def test_missing_trigger_after_arm_is_reported():
    record = trial("lost")
    record["observations"]["resource_manager"]["writes_before_arm"] = 0
    [issue] = violations(record)
    assert "arrived after the reader armed" in issue["detail"]


def test_wrong_payload_is_reported():
    record = trial("pulse")
    record["observations"]["reader"]["value"] = 7
    assert [v["rule"] for v in violations(record)] == ["payload_identity"]


@pytest.mark.parametrize("change", [
    lambda t: t["observations"]["reader"].update(pulse_received=False),
    lambda t: t["observations"]["resource_manager"].update(pulses_triggered=0),
    lambda t: t["observations"]["resource_manager"].update(writes=2),
    lambda t: t["observations"]["reader"].update(outcome="maybe"),
    lambda t: t.update(platform="posix-process"),
    lambda t: t["target"].update(release="7.1.0"),
    lambda t: t.update(restarts=1),
])
def test_inconsistent_evidence_is_rejected(change):
    record = copy.deepcopy(trial("pulse"))
    change(record)
    with pytest.raises(ValueError):
        violations(record)


def test_lost_requires_unread_reading_and_no_reported_input():
    record = trial("lost")
    record["observations"]["resource_manager"]["unread_at_end"] = False
    with pytest.raises(ValueError):
        violations(record)


def test_partial_execution_is_not_evidence():
    record = trial("lost")
    record["status"] = "depth_exhausted"
    assert violations(record) == []


def test_campaigns_and_profile_rules(tmp_path):
    for variant in ("faulty", "fixed"):
        campaign = load_campaign(ROOT / f"campaigns/notify_{variant}.yaml")
        assert campaign.scenario == "notify" and campaign.contract == "notified-delivery"
        assert campaign.max_restarts == 0 and campaign.fault_placements == (0,)
        assert session_key(campaign) == "notify:" + variant
    with pytest.raises(ValueError):
        Campaign("notify", "faulty", max_restarts=1)
    with pytest.raises(ValueError):
        Campaign("notify", "faulty", contract="fresh-only")
    with pytest.raises(ValueError, match="QNX kernel"):
        LocalBackend(tmp_path).binary(Campaign("notify", "faulty"))
    with pytest.raises(ValueError, match="QNX kernel"):
        ProcessBackend(tmp_path).binary(Campaign("notify", "faulty"))
