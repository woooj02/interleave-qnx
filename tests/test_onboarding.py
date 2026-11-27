import json
from pathlib import Path
import subprocess
import pytest
from interleave.cli import main
from interleave.sync import SyncCampaign


def test_init_creates_a_usable_campaign_and_preserves_existing_file(tmp_path):
    path = tmp_path / "my-test.json"
    args = ["init", "--program", "my-test", "--workers", "2", "--failure-exit", "42", "--output", str(path)]
    assert main(args) == 0
    original = path.read_bytes()
    campaign = SyncCampaign.from_dict(json.loads(original))
    assert campaign.program == "my-test" and campaign.failure_exits == (42,)
    assert main(args) == 2
    assert path.read_bytes() == original


def test_host_quickstart_builds_a_complete_review_and_labels_the_platform(tmp_path, capsys):
    output = tmp_path / "first-run"
    assert main(["quickstart", "--no-open", "--output", str(output)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["platform"] == "posix-process" and result["guest_stopped"] is False
    assert Path(result["review"]).is_file()
    acceptance = json.loads((output / "acceptance/acceptance.json").read_text())
    assert acceptance["passed"] and acceptance["platform"] == "posix-process"
    assert main(["quickstart", "--no-open", "--output", str(output)]) == 2


@pytest.mark.parametrize("existing_guest", [False, True])
def test_native_quickstart_cleans_up_only_its_guest_on_deployment_failure(tmp_path, monkeypatch, existing_guest):
    from interleave.onboarding import quickstart
    commands = []
    def external(command, **_):
        commands.append(command)
        value = ""
        code = 0
        if any(str(v).endswith("qnx_vm.py") for v in command):
            action = command[2]
            status = ("running" if existing_guest else "not_running") if action == "status" else ("started" if action == "start" else "stopped")
            value = json.dumps(dict(status=status))
        elif "deploy" in command:
            code = 2
        return subprocess.CompletedProcess(command, code, stdout=value)
    monkeypatch.setattr("interleave.onboarding.subprocess.run", external)
    with pytest.raises(ValueError):
        quickstart(tmp_path / "native", native=True, open_review=False)
    stopped = [c for c in commands if len(c) > 2 and str(c[1]).endswith("qnx_vm.py") and c[2] == "stop"]
    assert len(stopped) == (0 if existing_guest else 1)


@pytest.mark.parametrize("becomes_ready", [True, False])
def test_native_quickstart_allows_slow_boot_but_bounds_unavailable_guest(tmp_path, monkeypatch, becomes_ready):
    from interleave.onboarding import quickstart
    commands = []
    elapsed = 0.0
    def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds
    def external(command, **kwargs):
        nonlocal elapsed
        commands.append(command)
        value = ""
        code = 0
        if any(str(v).endswith("qnx_vm.py") for v in command):
            value = json.dumps(dict(status={"status": "not_running", "start": "started", "stop": "stopped"}[command[2]]))
        elif command[0] == "ssh":
            if not becomes_ready or elapsed < 100:
                elapsed += kwargs["timeout"]
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        elif "deploy" in command:
            code = 2  # Stop after proving that a slow but ready guest reaches deployment.
        return subprocess.CompletedProcess(command, code, stdout=value)
    monkeypatch.setattr("interleave.onboarding.subprocess.run", external)
    monkeypatch.setattr("interleave.onboarding.time.monotonic", lambda: elapsed)
    monkeypatch.setattr("interleave.onboarding.time.sleep", sleep)
    with pytest.raises(ValueError):
        quickstart(tmp_path / "native", native=True, open_review=False)
    assert any("deploy" in c for c in commands) is becomes_ready
    assert 100 <= elapsed < 200
    stopped = [c for c in commands if len(c) > 2 and str(c[1]).endswith("qnx_vm.py") and c[2] == "stop"]
    assert len(stopped) == 1
