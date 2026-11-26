"""Analytical wire transcripts test the checker; these are not native evidence."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import pytest
from interleave.sync import SyncBackend, SyncCampaign, deploy, digest, oracle
from interleave.sync_contract import check


class Synthetic:
    def __init__(self, workers=1, bound=0):
        self.sequences = [0] * workers
        self.occurrences = [0] * workers
        self.pending = {}
        self.completed = set()
        self.value = dict(schema_version=1, platform="qnx", scenario="mutex", variant="faulty", status="complete",
                          completion_policy="continue_enabled_else_lowest_v1", restarts=0,
                          identity=dict(application="1"*64, preload="2"*64, coordinator="3"*64, workers=workers, arguments=[], failure_exits=[]),
                          workers=workers, bound=bound, mutex_owner_offset=4,
                          events=[], decisions=[], confirmations=[], classification="", observations={}, observed_acquisitions=0,
                          startup_policy="workers_after_main_join_v1", interception_scope="executable_cpp_api_and_observed_mutex_v1")
        self.value["application_name"] = "synthetic"
        self.value["runner_sha256"] = digest(dict(program="synthetic", identity=self.value["identity"]))
        self.event("hello", 0xffffffff, sequence=0, tid=1)
        for actor in range(workers):
            self.event("start", actor)
        self.event("main_ready",0xffffffff,sequence=1,tid=1)

    def event(self, kind, actor, **fields):
        f = dict(kind=kind, actor=actor, tid=actor + 3, sequence=0, occurrence=0,
                 operation="none", address=0, mutex_kind=0, initial_owner=0, result=0, origin=0, cpp_calls=0)
        if actor != 0xffffffff:
            f.update(sequence=self.sequences[actor], occurrence=self.occurrences[actor])
            self.sequences[actor] += 1
        f.update(fields)
        self.value["events"].append(f)
        return f

    def request(self, actor, operation, address=4096, kind=1, owner=0):
        self.occurrences[actor] += 1
        self.pending[actor] = self.event("request", actor, operation=operation, address=address, mutex_kind=kind, initial_owner=owner)

    def grant(self, actor, choices, enabled, preemptions=0, resource=0, result=0):
        f = self.pending.pop(actor)
        if not result and f["operation"] in {"lock", "try"}:
            self.value["observed_acquisitions"] += 1
        self.value["events"].append(dict(f, kind="grant"))
        self.value["decisions"].append(dict(actor=actor, choices=choices, enabled=enabled, preemptions=preemptions,
                                             occurrence=f["occurrence"], operation=f["operation"], resource=resource, origin=f["origin"]))
        self.event("ack", actor, operation=f["operation"], address=f["address"], mutex_kind=0, result=result)

    def done(self, actor):
        self.event("done", actor)
        self.completed.add(actor)
        if len(self.completed)==self.value["workers"]:
            self.event("main_release",0xffffffff,sequence=1,tid=1)


def clean():
    t = Synthetic()
    t.request(0, "lock")
    t.grant(0, [0], [0])
    t.request(0, "unlock", owner=3)
    t.grant(0, [0], [0])
    t.done(0)
    t.value["application_exit"] = 0
    return t.value


def self_cycle():
    t = Synthetic()
    t.request(0, "lock")
    t.grant(0, [0], [0])
    t.request(0, "lock", owner=3)
    f = t.pending[0]
    t.value["events"].append(dict(f, kind="diagnostic_release"))
    t.event("diagnostic_ack", 0, operation="lock", address=4096, mutex_kind=0, result=45)
    t.value.update(classification="native-rejected-nonrecursive-reentry",
                   cycle=[dict(actor=0, occurrence=2, owner=0, owner_acquisition=1, resource=0, address=4096, mutex_kind=1)],
                   confirmations=[dict(actor=0, native_error=45, is_EDEADLK=True)])
    return t.value


def abba():
    t = Synthetic(2, 1)
    t.request(0, "lock", 4096)
    t.request(1, "lock", 8192)
    t.grant(0, [0, 1], [0, 1])
    t.request(0, "lock", 8192)
    t.grant(1, [0, 1], [0, 1], 1, 1)
    t.request(1, "lock", 4096, owner=3)
    cycle = []
    proofs = []
    for actor, owner, address, resource in [(0, 1, 8192, 1), (1, 0, 4096, 0)]:
        t.value["events"].append(dict(t.pending[actor], kind="diagnostic_release"))
        cycle.append(dict(actor=actor, occurrence=2, owner=owner, owner_acquisition=1, resource=resource, address=address, mutex_kind=1))
        proofs.append(dict(actor=actor, tid=actor+3, returned_tid=actor+3, pid_matches=True, devctl_error=0,
                           mutex_state=True, expected_object=address+4, kernel_object=address+4, matched=True))
    t.value.update(cycle=cycle, confirmations=proofs, classification="kernel-mutex-wait-cycle")
    return t.value


def test_analytical_clean_and_both_failure_classes():
    assert check(clean()) == []
    assert check(self_cycle())[0]["detail"] == "native-rejected-nonrecursive-reentry"
    assert check(abba())[0]["detail"] == "kernel-mutex-wait-cycle"


def test_cycle_predicate_retains_operation_identity_and_allows_aslr():
    original = abba()
    moved = deepcopy(original)
    for event in moved["events"]:
        if event["address"]:
            event["address"] += 65536
    for edge in moved["cycle"]:
        edge["address"] += 65536
    for proof in moved["confirmations"]:
        proof["expected_object"] += 65536
        proof["kernel_object"] += 65536
    assert check(original)[0]["rule"] == check(moved)[0]["rule"]
    moved["cycle"][0]["owner_acquisition"] = 99
    with pytest.raises(ValueError, match="cycle differs"):
        check(moved)


@pytest.mark.parametrize("field,value", [("returned_tid", 17), ("kernel_object", 4096), ("devctl_error", 3), ("pid_matches", False), ("mutex_state", False), ("matched", False)])
def test_kernel_confirmation_is_not_a_trusted_boolean(field, value):
    trial = abba()
    trial["confirmations"][0][field] = value
    with pytest.raises(ValueError):
        check(trial)


def test_bound_and_completion_are_reconstructed():
    trial = abba()
    trial["bound"] = 0
    with pytest.raises(ValueError, match="switch bound"):
        check(trial)
    trial = clean()
    trial["events"].pop()
    with pytest.raises(ValueError, match="completion"):
        check(trial)
    trial = clean()
    trial["application_exit"] = 5
    with pytest.raises(ValueError, match="completion"):
        check(trial)


@pytest.mark.parametrize("field,value", [("actor", True), ("sequence", 2**64), ("address", -1), ("mutex_kind", 9)])
def test_invalid_wire_values_never_become_clean(field, value):
    trial = clean()
    next(e for e in trial["events"] if e["kind"]=="request")[field] = value
    assert oracle(trial) == []
    assert trial["status"] == "oracle_error"


def test_choices_ack_and_constraint_tampering_are_rejected():
    trial = clean()
    trial["decisions"][0]["choices"] = []
    with pytest.raises(ValueError, match="choices"):
        check(trial)
    trial = clean()
    next(e for e in trial["events"] if e["kind"]=="ack")["result"] = 16
    with pytest.raises(ValueError, match="native result"):
        check(trial)
    with pytest.raises(ValueError, match="Unused"):
        check(clean(), constraints={99: 0})


def test_recursive_depth_is_not_a_deadlock_and_must_be_fully_released():
    t = Synthetic()
    for op in ["lock", "lock", "unlock", "unlock"]:
        t.request(0, op, kind=0, owner=0 if op=="lock" and not t.value["decisions"] else 3)
        t.grant(0, [0], [0])
    t.done(0)
    t.value["application_exit"] = 0
    assert check(t.value) == []
    t.value["events"][8]["operation"] = "destroy"
    with pytest.raises(ValueError):
        check(t.value)


def test_no_intercepted_mutexes_is_inconclusive_not_a_clean_certificate():
    t = Synthetic()
    t.done(0)
    t.value["application_exit"] = 0
    assert oracle(t.value) == []
    assert t.value["status"] == "oracle_error"
    assert "coverage" in t.value["oracle_error"]


def test_declared_test_exit_reuses_the_test_outcome_not_a_custom_profile():
    trial=clean()
    trial["identity"]["failure_exits"]=[42]
    trial["application_exit"]=42
    trial["classification"]="declared-test-exit"
    assert check(trial)==[dict(rule="test-exit:42",detail="Declared application test failure",exit_code=42)]
    trial["application_exit"]=43
    with pytest.raises(ValueError,match="completion"):
        check(trial)
    trial["application_exit"]=True
    with pytest.raises(ValueError,match="completion"):
        check(trial)


def test_main_cannot_be_released_before_the_worker_phase_completes():
    trial=clean()
    event=trial["events"].pop()
    trial["events"].insert(3,event)
    with pytest.raises(ValueError,match="Main released"):
        check(trial)


def test_cpp_api_calls_must_all_have_matching_native_mutex_requests():
    trial = clean()
    calls = 0
    for event in trial["events"]:
        if event["actor"] != 0:
            continue
        if event["kind"] == "request":
            calls += 1
        event["cpp_calls"] = calls
        event["origin"] = int(event["kind"] in {"request", "grant", "ack"})
    for decision in trial["decisions"]:
        decision["origin"] = 1
    assert check(trial) == []
    done = next(e for e in trial["events"] if e["kind"] == "done")
    done["cpp_calls"] += 1
    with pytest.raises(ValueError, match="C\\+\\+ API coverage"):
        check(trial)


@pytest.mark.parametrize("change", [dict(workers=True), dict(max_restarts=1), dict(max_preemptions=3), dict(program="../app"), dict(trial_timeout=float("nan")),
                                  dict(failure_exits=[True]), dict(failure_exits=[0]), dict(failure_exits=[170]), dict(failure_exits=[42,42])])
def test_campaign_rejects_unsupported_scope(change):
    value = dict(program="app", workers=2)
    value.update(change)
    with pytest.raises(ValueError):
        SyncCampaign(**value)


def test_compound_identity_covers_worker_count_arguments_and_all_binaries(tmp_path):
    for name in ["app", "libinterleave-mutex.so", "interleave-mutex-runner"]:
        (tmp_path/name).write_bytes(name.encode())
    class FakeService:
        def request(self, command, **fields):
            assert command == "describe"
            config = fields["configuration"]
            identity = dict(application=hashlib.sha256((tmp_path/"app").read_bytes()).hexdigest(),
                            preload=hashlib.sha256((tmp_path/"libinterleave-mutex.so").read_bytes()).hexdigest(),
                            coordinator=hashlib.sha256((tmp_path/"interleave-mutex-runner").read_bytes()).hexdigest(),
                            arguments=config["arguments"], workers=config["workers"], failure_exits=config["failure_exits"])
            return dict(metadata=dict(identity=identity, system="QNX", release="8.0.0", machine="synthetic",
                                      platform="qnx", control_transport="qnx-msgsend", receive_handle_bytes=8, mutex_owner_offset=4,
                                      control_version=5,startup_policy="workers_after_main_join_v1",interception_scope="executable_cpp_api_and_observed_mutex_v1"))
    backend = SyncBackend(tmp_path, "test", "/owned")
    backend.service = FakeService()
    values = {backend.fingerprint(c) for c in [SyncCampaign("app", 1), SyncCampaign("app", 2), SyncCampaign("app", 1, ("x",)),
                                             SyncCampaign("app", 1, failure_exits=[42])]}
    assert len(values) == 4
    assert digest({"a": 1, "b": 2}) == digest({"b": 2, "a": 1})
    (tmp_path/"app").write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed during"):
        backend.fingerprint(SyncCampaign("app", 1))


def test_deployment_rejects_nonbinary_and_external_inputs_before_ssh(tmp_path, monkeypatch):
    monkeypatch.setattr("interleave.sync.subprocess.run", lambda *_a, **_k: pytest.fail("Unexpected SSH operation"))
    for name in ["app", "libinterleave-mutex.so", "interleave-mutex-runner"]:
        (tmp_path/name).write_bytes(b"not an executable")
    with pytest.raises(ValueError, match="ELF"):
        deploy(tmp_path, "test", "/owned", ["app"])
    with pytest.raises(ValueError, match="basenames"):
        deploy(tmp_path, "test", "/owned", ["../outside"])
