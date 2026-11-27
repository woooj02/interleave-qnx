import hashlib
import json
from pathlib import Path
import signal
import shlex
import subprocess

import pytest

from interleave.cli import main
from interleave.engine import Campaign, explore, make_witness, reduce_failure, replay_witness
from interleave.process_backend import ProcessBackend, ssh_command

ROOT = Path(__file__).resolve().parents[1]


def test_doctor_finds_an_installed_sdk_without_a_sourced_environment(tmp_path, monkeypatch):
    from interleave import operations
    sdk = tmp_path / ".cache/qnx800"
    binary = sdk / "host/linux/x86_64/usr/bin"
    binary.mkdir(parents=True)
    for name in ["q++", "qcc"]:
        (binary / name).touch()
    (sdk / "target/qnx").mkdir(parents=True)
    (sdk / "qnxsdp-env.sh").touch()
    monkeypatch.setattr(operations, "ROOT", tmp_path)
    monkeypatch.setattr(operations, "qemu_environment", lambda: (None, {}))
    monkeypatch.delenv("QNX_HOST", raising=False)
    monkeypatch.delenv("QNX_TARGET", raising=False)
    report = operations.doctor()
    assert report["qnx_sdp_installed"] and report["qnx_cpp_compiler"]
    assert report["qnx_sdp_installation"] == "project-cache" and not report["qnx_sdp_environment"]
    assert not report["native_prerequisites_ready"]  # No local QEMU was reported.
    assert str(tmp_path) not in json.dumps(report)


def test_private_ssh_config_is_parsed_without_shell_interpolation(tmp_path, monkeypatch):
    configuration = tmp_path / "config with spaces; $literal"
    configuration.write_text("Host local-test\n    HostName 127.0.0.1\n    Port 29123\n")
    monkeypatch.setenv("INTERLEAVE_SSH_CONFIG", str(configuration))
    command = ssh_command("local-test")
    command.insert(1, "-G")  # Print OpenSSH's effective configuration; no network connection.
    result = subprocess.run(command, check=True, capture_output=True, text=True)
    assert "hostname 127.0.0.1\n" in result.stdout and "port 29123\n" in result.stdout
    monkeypatch.delenv("INTERLEAVE_SSH_CONFIG")
    assert "-F" not in ssh_command("local-test")


@pytest.fixture(scope="module")
def process_backend():
    with ProcessBackend(ROOT / "build") as backend:
        yield backend


@pytest.mark.parametrize("scenario", ["gateway", "registry"])
def test_process_search_gate_and_source_provenance(scenario, process_backend):
    result = explore(Campaign(scenario, "faulty"), process_backend)
    assert result["status"] == "failure"
    assert result["platform"] == "posix-process"
    assert result["levels"][0]["status"] == "complete"
    assert result["failure"]["bound"] == 1
    assert result["search_necessity_gate"]
    assert result["source_manifest"]["upstream"]["repository"] == "eclipse-score/communication"
    assert all(not path.startswith("/") for path in result["source_manifest"])
    if scenario == "gateway":
        assert [scope["restart_at"] for scope in result["levels"][0]["placements"]] == [0, 2]
        trial = result["failure"]["trial"]
        fault = trial["fault_decisions"][0]
        assert fault["signal"] == signal.SIGKILL
        assert fault["terminated_pid"] != fault["replacement_pid"]
        assert fault["preemption_cost"] == 0
        assert fault["retired_incarnation"] == 1 and fault["replacement_incarnation"] == 2
        assert trial["restarts"] == 1
        assert all(sample["processes_alive"] for sample in trial["observations"]["consumer_samples"])
        assert any(d["incarnation"] == 2 for d in trial["decisions"] if d["actor"] in {0, 1})


@pytest.mark.parametrize("scenario,orders", [("gateway", 45), ("registry", 22)])
def test_process_repairs_complete_bounded_campaign(scenario, orders, process_backend):
    result = explore(Campaign(scenario, "fixed"), process_backend)
    assert result["status"] == "clean_within_bounds"
    assert result["total_trials"] == orders
    assert all(scope["status"] == "complete" for level in result["levels"] for scope in level["placements"])


@pytest.fixture(scope="module")
def handoff_backend():
    with ProcessBackend(ROOT / "build", completion_policy="qnx_wake_handoff_v1") as backend:
        yield backend


def test_wake_handoff_policy_matches_ordinary_qnx_scheduling(handoff_backend):
    # Gateway: a woken forwarder runs before activation installs its cursor, so the normal order already fails,
    # as ordinary QNX runs did. Registry: the race still needs a forced switch (0 failures in 1000 QNX runs).
    gateway = explore(Campaign("gateway", "faulty"), handoff_backend)
    assert gateway["completion_policy"] == "qnx_wake_handoff_v1"
    assert gateway["status"] == "failure" and gateway["failure"]["bound"] == 0 and gateway["failure"]["trial_number"] == 1
    assert not gateway.get("search_necessity_gate")
    decisions = gateway["failure"]["trial"]["decisions"]
    assert decisions[0]["woken"] == [] and decisions[0]["selection"] == "completion_policy"
    woken = [i for i, d in enumerate(decisions) if d["woken"] and d["actor"] == d["woken"][0]]
    assert any(decisions[i]["actor"] == 1 and decisions[i - 1]["actor"] == 0 for i in woken)
    assert all(d["preemptions"] == 0 for d in decisions)
    registry = explore(Campaign("registry", "faulty"), handoff_backend)
    assert registry["failure"]["bound"] == 1 and registry["search_necessity_gate"]
    for scenario in ("gateway", "registry"):
        assert explore(Campaign(scenario, "fixed"), handoff_backend)["status"] == "clean_within_bounds"


def test_wake_handoff_witness_replays_under_its_own_policy(handoff_backend, process_backend):
    campaign = Campaign("gateway", "faulty")
    result = explore(campaign, handoff_backend)
    result["reduction"] = reduce_failure(campaign, handoff_backend, result["failure"])
    witness = make_witness(result)
    assert witness["completion_policy"] == "qnx_wake_handoff_v1"
    assert replay_witness(witness, handoff_backend, 3)["reproduction_rate"] == "3/3"
    with pytest.raises(ValueError, match="completion policy"):
        replay_witness(witness, process_backend, 1)
    with pytest.raises(ValueError, match="Unsupported completion policy"):
        ProcessBackend(ROOT / "build", completion_policy="fifo")


def test_fault_domain_must_finish_before_a_higher_bound(process_backend):
    result = explore(Campaign("gateway", "faulty", max_trials=2), process_backend)
    assert result["status"] == "inconclusive"
    assert result["levels"][0]["status"] == "budget_exhausted"
    assert len(result["levels"]) == 1
    assert result["levels"][0]["placements"][0]["status"] == "complete"
    assert result["levels"][0]["placements"][1]["status"] == "budget_exhausted"
    assert not result.get("search_necessity_gate")


def test_no_restart_control_is_clean(process_backend):
    result = explore(Campaign("gateway", "faulty", max_restarts=0, max_preemptions=1), process_backend)
    assert result["status"] == "clean_within_bounds"


def test_process_reduction_rechecks_fault_and_replays(process_backend):
    campaign = Campaign("gateway", "faulty")
    failure = explore(campaign, process_backend)["failure"]
    reduced = reduce_failure(campaign, process_backend, failure)
    assert reduced["after"]["constraints"] < reduced["before"]["constraints"]
    assert reduced["fault_candidates_rechecked"] == 1
    assert reduced["after"]["restarts"] == reduced["before"]["restarts"] == 1
    witness = {"schema_version": 1, "campaign": reduced["campaign"], "bound": failure["bound"],
               "constraints": reduced["constraints"], "restart_at": reduced["restart_at"],
               "platform": process_backend.platform, "completion_policy": process_backend.completion_policy,
               "runner_sha256": reduced["trial"]["runner_sha256"], "failure_rule": reduced["failure_rule"],
               "source_manifest": reduced["trial"]["source_manifest"]}
    result = replay_witness(witness, process_backend)
    assert result["reproduction_rate"] == "20/20"
    assert all(attempt["trial"]["restarts"] == 1 for attempt in result["trials"])


def test_abort_cleanup_leaves_service_usable(process_backend):
    limited = process_backend.run(Campaign("gateway", "fixed", max_grants=1), 0, {})
    assert limited["status"] == "depth_exhausted"
    invalid = process_backend.run(Campaign("gateway", "fixed"), 0, {0: 1})
    assert invalid["status"] == "invalid_schedule"
    server_pid = process_backend.sessions["fixed"].process.pid
    assert not list(Path("/dev/shm").glob(f"interleave-{server_pid}-*"))
    clean = process_backend.run(Campaign("registry", "fixed"), 0, {})
    assert clean["status"] == "complete"
    assert process_backend.sessions["fixed"].process.pid == server_pid


def test_bad_manifest_does_not_poison_persistent_session(process_backend):
    session = process_backend.session(Campaign("registry", "fixed"))
    with pytest.raises(ValueError):
        session.request("trial", unsupported=True)
    assert session.request("describe")["metadata"]["platform"] == "posix-process"


@pytest.mark.parametrize("length", [0, 3, 55, 56, 63, 64, 65, 4096])
def test_native_digest_matches_independent_hashlib(length, tmp_path):
    data = bytes((i * 17 + 9) % 256 for i in range(length))
    path = tmp_path / "input.bin"
    path.write_bytes(data)
    run = subprocess.run([str(ROOT / "build/interleave-process-before"), "--digest", str(path)],
                         check=True, text=True, capture_output=True)
    assert run.stdout.strip() == hashlib.sha256(data).hexdigest()


def test_ssh_mode_cannot_label_a_linux_runner_as_qnx(tmp_path, monkeypatch):
    shim = tmp_path / "ssh"
    binary = ROOT / "build/interleave-process-before"
    shim.write_text("#!/bin/sh\nexec " + shlex.quote(str(binary)) + " --serve\n")
    shim.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    with ProcessBackend(ROOT / "build", target="test-target", remote_dir="/unused") as backend:
        with pytest.raises(ValueError, match="identity"):
            backend.fingerprint(Campaign("registry", "faulty"))


def test_process_cli_report_replay_benchmark_and_deployment_guard(tmp_path, capsys):
    prefix = ["--build-dir", str(ROOT / "build"), "--backend", "process"]
    assert main(prefix + ["run", str(ROOT / "campaigns/gateway_faulty.yaml"), "--output", str(tmp_path)]) == 1
    capsys.readouterr()
    witness = tmp_path / "witness.json"
    assert main(["--build-dir", str(ROOT / "build"), "replay", str(witness), "--runs", "3"]) == 0
    assert json.loads(capsys.readouterr().out)["reproduction_rate"] == "3/3"
    html = (tmp_path / "report.html").read_text()
    assert "Real Linux processes" in html
    assert "Executed process faults" in html
    assert "consumer observer" in html
    assert "modeled restart" not in html
    assert main(prefix + ["benchmark", "--runs", "3", "--warmup", "1", "--output", str(tmp_path / "perf")]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["runs"] == 3 and result["warmup_runs"] == 1
    assert result["p95_seconds"] >= result["p50_seconds"] > 0
    assert main(["--build-dir", str(ROOT / "build"), "--target", "test-target",
                 "--remote-dir", "/unused", "deploy"]) == 2
    assert "QNX" in capsys.readouterr().err


def test_control_lifecycle_probe_exercises_real_ipc():
    completed = subprocess.run([str(ROOT / "build/interleave-control-probe")],
                               check=True, capture_output=True, text=True, timeout=15)
    result = json.loads(completed.stdout)
    assert result["platform"] == "posix-process"
    assert result["passed"]
    assert result["timeout"]["sender_timeout_observed"]
    assert result["timeout"]["late_reply_rejected"]
    assert result["stale_grant_rejected"]
    assert result["channel_abort_releases_sender"]
    assert result["coordinator_death_releases_sender"]


def test_transport_loss_keeps_unknown_counts_inconclusive(process_backend, monkeypatch):
    campaign = Campaign("registry", "fixed")
    session = process_backend.session(campaign)
    original = session.request
    def timeout(command, **kwargs):
        if command == "trial":
            raise TimeoutError("simulated missing response")
        return original(command, **kwargs)
    monkeypatch.setattr(session, "request", timeout)
    trial = process_backend.run(campaign, 0, {})
    assert trial["status"] == "transport_timeout"
    assert trial["restarts"] is None and not trial["trace_available"]
    assert process_backend.run(campaign, 0, {})["status"] == "complete"
