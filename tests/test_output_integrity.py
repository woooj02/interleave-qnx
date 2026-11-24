import json
from pathlib import Path
import sys

import pytest

from interleave import cli
from interleave.operations import benchmark

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("retained", [
    {"report.json": b"old result", "witness.json": b"old witness", "trials.jsonl": b"old trials\n"},
    {"trials.jsonl": b""},
    {"unrelated.txt": b"user content"},
])
def test_failed_campaign_reuse_preserves_completed_partial_and_unrelated_files(tmp_path, capsys, retained):
    for name, value in retained.items():
        (tmp_path / name).write_bytes(value)
    assert cli.main(["--build-dir", str(tmp_path / "missing-build"), "run",
                     str(ROOT / "campaigns/gateway_faulty.yaml"), "--output", str(tmp_path)]) == 2
    assert "new or empty directory" in capsys.readouterr().err
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == retained


def test_campaign_reservation_cannot_truncate_a_journal_created_after_the_empty_check(tmp_path, monkeypatch):
    original = cli.prepare_empty_directory
    def concurrent_writer(directory):
        original(directory)
        (directory / "trials.jsonl").write_text("another execution\n")
    monkeypatch.setattr(cli, "prepare_empty_directory", concurrent_writer)
    assert cli.main(["--build-dir", str(tmp_path / "missing-build"), "run",
                     str(ROOT / "campaigns/gateway_faulty.yaml"), "--output", str(tmp_path)]) == 2
    assert (tmp_path / "trials.jsonl").read_text() == "another execution\n"


def test_benchmark_reuse_rejects_before_any_target_work(tmp_path):
    class NoExecution:
        def run(self, *_args, **_kwargs):
            raise AssertionError("A rejected output must not start a trial")
        def fault_choices(self, _campaign):
            raise AssertionError("A rejected output must not query the target")
    previous = b'{"retained":"timing samples"}\n'
    (tmp_path / "benchmark.json").write_bytes(previous)
    with pytest.raises(ValueError, match="new or empty"):
        benchmark(NoExecution(), "registry", 1, 0, tmp_path)
    assert (tmp_path / "benchmark.json").read_bytes() == previous


def test_full_validator_rejects_reused_root_before_target_initialization(tmp_path, monkeypatch):
    from tools import validate
    retained = tmp_path / "acceptance.json"
    retained.write_text('{"historical":true}')
    def no_backend(*_args, **_kwargs):
        raise AssertionError("No target should initialize for a reused acceptance root")
    monkeypatch.setattr(validate, "ProcessBackend", no_backend)
    monkeypatch.setattr(sys, "argv", ["validate.py", "--local", "--output", str(tmp_path)])
    with pytest.raises(FileExistsError):
        validate.main()
    assert json.loads(retained.read_text()) == {"historical": True}
