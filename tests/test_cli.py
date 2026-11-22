import json
from pathlib import Path

import pytest

from interleave.cli import main

ROOT = Path(__file__).resolve().parents[1]


def test_cli_discovers_writes_replays_and_checks_fingerprint(tmp_path, capsys):
    prefix = ["--build-dir", str(ROOT / "build")]
    result = main(prefix + ["run", str(ROOT / "campaigns/gateway_faulty.yaml"), "--output", str(tmp_path)])
    assert result == 1
    summary = json.loads(capsys.readouterr().out)
    assert summary["first_failing_bound"] == 1
    assert summary["search_necessity_gate"]
    html = (tmp_path / "report.html").read_text()
    assert "Verified reduction" in html
    assert "modeled restart" in html
    assert "activation.ready" in html
    witness = tmp_path / "witness.json"
    assert main(prefix + ["replay", str(witness)]) == 0
    assert json.loads(capsys.readouterr().out)["reproduced"]
    data = json.loads(witness.read_text())
    data["runner_sha256"] = "0" * 64
    witness.write_text(json.dumps(data))
    assert main(prefix + ["replay", str(witness)]) == 2
    assert "fingerprint" in capsys.readouterr().err


def test_invalid_campaign_is_a_clear_error(tmp_path, capsys):
    campaign = tmp_path / "invalid.yaml"
    campaign.write_text("schema_version: 1\nscenario: gateway\nvariant: faulty\nsecret_option: true\n")
    assert main(["run", str(campaign), "--output", str(tmp_path / "out")]) == 2
    assert "Unknown campaign fields" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()

