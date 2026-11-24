import json
from pathlib import Path

import pytest

from interleave.cli import main

ROOT = Path(__file__).resolve().parents[1]


def test_cli_discovers_writes_replays_and_checks_fingerprint(tmp_path, capsys):
    prefix = ["--build-dir", str(ROOT / "build"), "--backend", "threaded"]
    result = main(prefix + ["run", str(ROOT / "campaigns/gateway_faulty.yaml"), "--output", str(tmp_path)])
    assert result == 1
    summary = json.loads(capsys.readouterr().out)
    assert summary["first_failing_bound"] == 1
    assert summary["search_necessity_gate"]
    journal = [json.loads(line) for line in (tmp_path / "trials.jsonl").read_text().splitlines()]
    assert sum(event["phase"] == "search" for event in journal) == summary["trials"]
    assert any(event["phase"] == "reduce_constraint" and event["accepted"] for event in journal)
    html = (tmp_path / "report.html").read_text()
    assert "Verified reduction" in html
    assert "modeled restart" in html
    assert "activation.ready" in html
    witness = tmp_path / "witness.json"
    assert main(prefix + ["replay", str(witness)]) == 0
    replay = json.loads(capsys.readouterr().out)
    assert replay["reproduced"]
    assert replay["reproduction_rate"] == "20/20"
    assert replay["requested_runs"] == 20
    assert replay["inconclusive_runs"] == 0
    raw_replay = json.loads((tmp_path / "replay.json").read_text())
    assert len(raw_replay["trials"]) == 20
    assert "20/20" in (tmp_path / "replay.html").read_text()
    assert main(prefix + ["replay", str(witness), "--runs", "3", "--output", str(tmp_path / "three")]) == 0
    assert json.loads(capsys.readouterr().out)["reproduction_rate"] == "3/3"
    assert (tmp_path / "three/replay.json").is_file()
    data = json.loads(witness.read_text())
    data["runner_sha256"] = "0" * 64
    witness.write_text(json.dumps(data))
    assert main(prefix + ["replay", str(witness), "--output", str(tmp_path / "changed-runner")]) == 2
    assert "fingerprint" in capsys.readouterr().err


def test_invalid_campaign_is_a_clear_error(tmp_path, capsys):
    campaign = tmp_path / "invalid.yaml"
    campaign.write_text("schema_version: 1\nscenario: gateway\nvariant: faulty\nsecret_option: true\n")
    assert main(["run", str(campaign), "--output", str(tmp_path / "out")]) == 2
    assert "Unknown campaign fields" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_cli_clean_inconclusive_and_comparison_exit_codes(tmp_path, capsys):
    prefix = ["--build-dir", str(ROOT / "build")]
    faulty, fixed, limited = [tmp_path / name for name in ["faulty", "fixed", "limited"]]
    assert main(prefix + ["run", str(ROOT / "campaigns/registry_faulty.yaml"), "--output", str(faulty)]) == 1
    assert main(prefix + ["run", str(ROOT / "campaigns/registry_fixed.yaml"), "--output", str(fixed)]) == 0
    campaign = tmp_path / "limited.yaml"
    campaign.write_text("schema_version: 1\nscenario: registry\nvariant: fixed\nbounds:\n  max_trials: 1\n")
    assert main(prefix + ["run", str(campaign), "--output", str(limited)]) == 2
    capsys.readouterr()
    assert main(["compare", str(faulty / "report.json"), str(fixed / "report.json"),
                 "--output", str(tmp_path / "comparison")]) == 0
    assert json.loads(capsys.readouterr().out)["repair_confirmed_within_bounds"]
    assert "Repair confirmed within the declared bounds" in (tmp_path / "comparison/comparison.html").read_text()
    assert main(["compare", str(faulty / "report.json"), str(faulty / "report.json")]) == 1
    assert not json.loads(capsys.readouterr().out)["repair_confirmed_within_bounds"]
    assert main(["compare", str(fixed / "report.json"), str(fixed / "report.json")]) == 2
    assert not json.loads(capsys.readouterr().out)["baseline_contains_violation"]
    assert main(["compare", str(fixed / "report.json"), str(faulty / "report.json")]) == 2
    assert not json.loads(capsys.readouterr().out)["baseline_contains_violation"]
    unwitnessed = json.loads((faulty / "report.json").read_text())
    unwitnessed["failure"]["violations"] = []
    unwitnessed_path = tmp_path / "unwitnessed.json"
    unwitnessed_path.write_text(json.dumps(unwitnessed))
    assert main(["compare", str(unwitnessed_path), str(faulty / "report.json")]) == 2
    assert not json.loads(capsys.readouterr().out)["baseline_contains_violation"]
    assert main(["compare", str(faulty / "report.json"), str(limited / "report.json")]) == 2
    assert "matching" in capsys.readouterr().err

