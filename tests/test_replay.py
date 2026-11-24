import copy
import json

import pytest

from interleave.engine import Campaign, replay_witness


class ScriptedBackend:
    platform = "host-threaded"
    completion_policy = "continue_enabled_else_lowest_v1"

    def __init__(self, trials):
        self.trials = iter(trials)
        self.calls = 0

    def fingerprint(self, campaign):
        return "c" * 64

    def run(self, campaign, bound, constraints):
        self.calls += 1
        return next(self.trials)


def trial(status="complete", preparations=1, remaining=1):
    return {"schema_version": 1, "platform": "host-threaded", "scenario": "registry",
            "variant": "faulty", "completion_policy": ScriptedBackend.completion_policy,
            "runner_sha256": "c" * 64, "status": status, "decisions": [],
            "duration_seconds": 0.01,
            "observations": {"preparations": preparations, "remaining_active_logs": remaining}}


def witness():
    return {"schema_version": 1, "platform": "host-threaded",
            "campaign": Campaign("registry", "faulty").__dict__, "bound": 1,
            "constraints": {"1": 1}, "completion_policy": ScriptedBackend.completion_policy,
            "runner_sha256": "c" * 64, "failure_rule": "recovery_complete"}


def test_replay_rate_counts_other_failures_clean_runs_and_timeouts():
    backend = ScriptedBackend([trial(), trial(preparations=0, remaining=0),
                               trial(remaining=0), trial(status="trial_timeout")])
    result = replay_witness(witness(), backend, runs=4)
    assert result["status"] == "partial_reproduction"
    assert result["reproduction_rate"] == "1/4"
    assert not result["reproduced"]
    assert result["requested_runs"] == result["attempted_runs"] == 4
    assert result["completed_runs"] == 3
    assert result["nonreproducing_runs"] == 2
    assert result["inconclusive_runs"] == 1
    assert result["trials"][1]["violations"][0]["rule"] == "single_preparation"
    assert result["trials"][3]["trial"]["status"] == "trial_timeout"


def test_replay_preserves_oracle_error_as_inconclusive():
    invalid = trial()
    invalid["scenario"] = "gateway"
    invalid["observations"] = {"publisher_boundary": {"source_instance": 7, "sequence": 10},
                               "publications": [], "consumer_samples": []}
    data = witness()
    data["campaign"] = Campaign("gateway", "faulty").__dict__
    data["failure_rule"] = "freshness"
    result = replay_witness(data, ScriptedBackend([invalid]), runs=1)
    assert result["reproduction_rate"] == "0/1"
    assert result["inconclusive_runs"] == 1
    assert result["trials"][0]["trial"]["status"] == "oracle_error"
    assert "boundary" in result["trials"][0]["trial"]["oracle_error"]


@pytest.mark.parametrize("field,value,message", [
    ("runner_sha256", "0" * 64, "fingerprint"),
    ("completion_policy", "unrecognized_v1", "completion policy"),
    ("checker_sha256", "0" * 64, "checker"),
])
def test_replay_rejects_changed_runner_or_policy_before_execution(field, value, message):
    data = copy.deepcopy(witness())
    data[field] = value
    backend = ScriptedBackend([])
    with pytest.raises(ValueError, match=message):
        replay_witness(data, backend)
    assert backend.calls == 0


@pytest.mark.parametrize("runs", [0, -1, True, 1.5, 10001])
def test_replay_rejects_invalid_repeat_count(runs):
    with pytest.raises(ValueError, match="Replay runs"):
        replay_witness(witness(), ScriptedBackend([]), runs=runs)


def test_cli_interruption_preserves_completed_and_unconfirmed_attempts(tmp_path, monkeypatch, capsys):
    from interleave import cli
    def interrupted():
        yield trial()
        yield trial(status="trial_timeout")
        raise KeyboardInterrupt
    backend = ScriptedBackend(interrupted())
    monkeypatch.setattr(cli, "LocalBackend", lambda _: backend)
    path = tmp_path / "witness.json"
    path.write_text(json.dumps(witness()))
    directory = tmp_path / "replay"
    assert cli.main(["--backend", "threaded", "replay", str(path), "--runs", "3", "--output", str(directory)]) == 2
    files = list(directory.glob("replay-attempts-*.jsonl"))
    assert len(files) == 1
    events = [json.loads(line) for line in files[0].read_text().splitlines()]
    assert [(event["phase"], event["attempt"]) for event in events] == [
        ("replay_attempt_started", 1), ("replay_attempt_completed", 1),
        ("replay_attempt_started", 2), ("replay_attempt_completed", 2), ("replay_attempt_started", 3)]
    assert events[1]["reproduced"] is True
    assert events[3]["trial"]["status"] == "trial_timeout" and events[3]["reproduced"] is False
    assert not (directory / "replay.json").exists()
    assert "interrupted" in capsys.readouterr().err.lower()
