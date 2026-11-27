"""Synthetic oracle/unit inputs. These tests do not establish QNX execution."""
from copy import deepcopy
from pathlib import Path

import pytest

from interleave.contracts import violations
from interleave.engine import Campaign, LocalBackend, evaluate
from interleave.process_backend import ProcessBackend


@pytest.fixture
def kernel_records():
    before = {"owner_pid": 100, "requested_coid": 1073741825, "returned_coid": 1073741825,
              "server_pid": 200, "server_channel": 1, "flags": 0, "dead_flag": 1}
    after = {**before, "server_pid": 300, "server_channel": 2}
    return {"status": "complete", "platform": "qnx", "control_transport": "qnx-msgsend", "scenario": "coid",
        "target": {"system": "QNX", "release": "8.0.0"}, "restarts": 1,
        "processes": {"connection_manager": 100, "initial_endpoint": 200, "replacement_endpoint": 300},
        "fault_decisions": [{"action": "restart", "terminated_pid": 200, "replacement_pid": 300,
                             "placement_grant": 0, "signal": 9}],
        "decisions": [{"actor": actor, "checkpoint": point} for actor, point in
                      [(0, "notification.arm"), (1, "reconnector.before_replace"),
                       (0, "notification.before_receive"), (0, "notification.before_cleanup")]],
        "observations": {"connection_before": before, "connection_after": after,
            "endpoint_before": {"pid": 200, "channel": 1, "generation": 1, "alive": True, "observer_reply": 1},
            "endpoint_after": {"pid": 300, "channel": 2, "generation": 2, "alive": True, "observer_reply": 2},
            "owner_alive": True, "reconnection_completed": True,
            "notification": {"code": -35, "coid": 1073741825, "query_return": 1073741825,
                "after_reconnect": True, "detach_attempted": False, "detach_return": None, "detach_errno": 0}}}


def test_exact_current_kernel_connection_is_clean_even_after_stale_pulse(kernel_records):
    assert violations(kernel_records) == []


@pytest.mark.parametrize("change", ["next_coid", "wrong_peer", "dead_peer_flag", "missing_coid"])
def test_positive_lookup_is_not_proof_of_the_exact_live_connection(kernel_records, change):
    connection = kernel_records["observations"]["connection_after"]
    if change == "next_coid": connection["returned_coid"] += 1
    elif change == "wrong_peer": connection["server_pid"] = 400
    elif change == "dead_peer_flag": connection["flags"] = connection["dead_flag"]
    else: connection["returned_coid"] = -1
    assert [v["rule"] for v in violations(kernel_records)] == ["live_connection"]


@pytest.mark.parametrize("change", ["missing_probe", "dead_owner", "non_reused_id", "wrong_pulse", "order_conflict", "boolean_handle", "malformed_target"])
def test_missing_or_contradictory_kernel_context_is_inconclusive(kernel_records, change):
    data = kernel_records["observations"]
    if change == "missing_probe": data["endpoint_after"]["observer_reply"] = 0
    elif change == "dead_owner": data["owner_alive"] = False
    elif change == "non_reused_id": data["connection_after"]["requested_coid"] += 1
    elif change == "wrong_pulse": data["notification"]["code"] = -34
    elif change == "order_conflict": data["notification"]["after_reconnect"] = False
    elif change == "boolean_handle": data["connection_after"]["requested_coid"] = True
    else: kernel_records["target"] = []
    assert evaluate(kernel_records) == []
    assert kernel_records["status"] == "oracle_error"


def test_early_cleanup_and_no_restart_control_are_distinct_clean_cases(kernel_records):
    early = deepcopy(kernel_records)
    early["decisions"] = [early["decisions"][i] for i in [0, 2, 3, 1]]
    early["observations"]["notification"].update(after_reconnect=False, query_return=1073741826,
        detach_attempted=True, detach_return=0)
    assert violations(early) == []  # Lookup can skip the dead coid to a higher live one.
    control = deepcopy(kernel_records)
    control.update(restarts=0, fault_decisions=[], decisions=control["decisions"][:2])
    data = control["observations"]
    data.update(connection_after=deepcopy(data["connection_before"]), endpoint_after=deepcopy(data["endpoint_before"]),
                reconnection_completed=False, notification=None)
    assert violations(control) == []


def test_native_only_profile_rejects_linux_execution_before_starting_a_service(tmp_path):
    campaign = Campaign("coid", "faulty")
    assert campaign.fault_placements == (0, 1) and campaign.contract == "live-connection"
    with pytest.raises(ValueError, match="QNX"):
        LocalBackend(tmp_path).binary(campaign)
    with ProcessBackend(tmp_path) as backend:
        with pytest.raises(ValueError, match="QNX"):
            backend.fingerprint(campaign)
        assert not backend.sessions
    with pytest.raises(ValueError, match="placement"):
        Campaign("coid", "faulty", restart_placements=(2,))


def test_different_profiles_do_not_share_the_same_variant_service(monkeypatch):
    class FakeService:
        def __init__(self, command): self.coid = "interleave-coid-before" in command[-1]
        def request(self, command, *, timeout):
            assert command == "describe" and timeout == 120
            return {"metadata": {"platform": "qnx", "variant": "faulty", "profiles": 4 if self.coid else 3,
                "completion_policy": "continue_enabled_else_lowest_v1", "runner_sha256": ("2" if self.coid else "1") * 64,
                "source_manifest": {"fixture": "oracle-unit-test"}, "system": "QNX", "release": "8.0.0",
                "control_transport": "qnx-msgsend", "receive_handle_bytes": 8}}
        def close(self): pass
    monkeypatch.setattr("interleave.process_backend.Service", FakeService)
    with ProcessBackend(Path("unused"), target="unit-test-only", remote_dir="/unused") as backend:
        assert backend.fingerprint(Campaign("registry", "faulty")) == "1" * 64
        assert backend.fingerprint(Campaign("coid", "faulty")) == "2" * 64
        assert set(backend.sessions) == {"faulty", "coid:faulty"}
