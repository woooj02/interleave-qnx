"""End-to-end artifact/CI semantics using explicitly synthetic execution data."""
from copy import deepcopy
import hashlib
import json
import pytest
from interleave.sync_cli import main, page
from interleave.sync_audit import audit
from interleave.sync import digest
from test_sync import clean, self_cycle


class AnalyticalBackend:
    platform = "qnx"
    completion_policy = "continue_enabled_else_lowest_v1"
    supports_fault_search = False
    def __init__(self, *_): pass
    def __enter__(self): return self
    def __exit__(self, *_): pass
    def fingerprint(self, campaign): return digest(dict(program=campaign.program, identity=self_cycle()["identity"]))
    def run(self, campaign, bound, constraints):
        t = deepcopy(self_cycle() if campaign.program == "bad" else clean())
        t["bound"], t["variant"] = bound, campaign.variant
        t["application_name"] = campaign.program
        t["runner_sha256"] = self.fingerprint(campaign)
        t["target"] = dict(system="QNX", release="8.0.0", machine="synthetic")
        return t


def campaign(tmp_path, program):
    path = tmp_path / (program + ".json")
    path.write_text(json.dumps(dict(schema_version=2, application=dict(program=program, workers=1), bounds=dict(max_preemptions=0))))
    return path


def run(tmp_path, monkeypatch, program):
    monkeypatch.setattr("interleave.sync_cli.SyncBackend", AnalyticalBackend)
    output = tmp_path/program
    code = main(["--target", "synthetic", "--remote-dir", "/synthetic", "run", str(campaign(tmp_path, program)), "--output", str(output)])
    return code, output


def test_cli_bound_clean_and_counterexample_and_replay(tmp_path, monkeypatch):
    code, good = run(tmp_path, monkeypatch, "good")
    assert code == 0 and audit(good/"report.json")["bounded_frontier_exhausted"]
    code, bad = run(tmp_path, monkeypatch, "bad")
    assert code == 1 and audit(bad/"report.json")["verified"]
    assert json.loads((bad/"report.json").read_text())["reduction"]["after"]["constraints"] == 0
    output = tmp_path/"replay"
    assert main(["--target", "synthetic", "--remote-dir", "/synthetic", "replay", str(bad/"witness.json"), "--runs", "3", "--output", str(output)]) == 0
    assert json.loads((output/"replay.json").read_text())["reproduction_rate"] == "3/3"


def test_failed_output_reuse_preserves_journal(tmp_path, monkeypatch):
    _, output = run(tmp_path, monkeypatch, "good")
    before = (output/"trials.jsonl").read_bytes()
    assert main(["--target", "synthetic", "--remote-dir", "/synthetic", "run", str(tmp_path/"good.json"), "--output", str(output)]) == 2
    assert (output/"trials.jsonl").read_bytes() == before


def test_audit_rejects_journal_corruption_and_false_clean_claim(tmp_path, monkeypatch):
    _, output = run(tmp_path, monkeypatch, "bad")
    report = json.loads((output/"report.json").read_text())
    report["status"] = "clean_within_bounds"
    (output/"report.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="unexplored frontier"):
        audit(output/"report.json")
    (output/"trials.jsonl").write_text("{}\n")
    with pytest.raises(ValueError, match="hash mismatch"):
        audit(output/"report.json")


def test_audit_reconstructs_choices_even_when_journal_hash_is_replaced(tmp_path, monkeypatch):
    _, output = run(tmp_path, monkeypatch, "good")
    row = json.loads((output/"trials.jsonl").read_text())
    row["trial"]["decisions"][0]["choices"] = []
    raw = json.dumps(row) + "\n"
    (output/"trials.jsonl").write_text(raw)
    report = json.loads((output/"report.json").read_text())
    report["trial_journal"]["sha256"] = hashlib.sha256(raw.encode()).hexdigest()
    (output/"report.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="choices"):
        audit(output/"report.json")


def test_report_explains_the_native_outcome_and_keeps_test_output_inert(tmp_path):
    trial = self_cycle()
    trial["application_stdout"] = '</pre><script>window.injected=true</script>'
    report = dict(status="failure", total_trials=1, bounds=dict(max_preemptions=0), failure=dict(trial=trial))
    output = tmp_path / "report.html"
    page(output, report)
    rendered = output.read_text()
    assert "QNX rejected the request with EDEADLK" in rendered
    assert "The lock dependency" in rendered and "Worker 0" in rendered
    assert 'class="status fail"' in rendered
    assert '<script>window.injected' not in rendered and '&lt;script&gt;' in rendered
    report.update(status="inconclusive", failure=None, sample_passing_trial=clean())
    page(output, report)
    assert "did not complete the declared search" in output.read_text()
    assert 'class="status pending"' in output.read_text()
    assert "observed workers completed" not in output.read_text()
    report['sample_passing_trial'] = None
    report['inconclusive_trial'] = dict(status='inconclusive', reason='unsupported_api_or_main_activity_code_110',
                                      application_name='my-component-test', workers=2)
    page(output, report)
    assert 'condition wait' in output.read_text() and 'explicit-checkpoint interface' in output.read_text()
    assert 'my-component-test · 2 workers' in output.read_text()


def test_single_public_cli_runs_replays_audits_and_compares_application_tests(tmp_path, monkeypatch, capsys):
    from interleave.cli import main as interleave
    monkeypatch.setattr("interleave.sync_cli.SyncBackend", AnalyticalBackend)
    common = ["--target", "synthetic", "--remote-dir", "/synthetic"]
    before, after = tmp_path / "before", tmp_path / "after"
    assert interleave(common + ["run", str(campaign(tmp_path, "bad")), "--output", str(before), "--progress"]) == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out)["status"] == "failure"
    assert "Preparing the QNX application runner" in captured.err and "Search trial 1" in captured.err
    assert "Reduction check" in captured.err
    assert interleave(common + ["run", str(campaign(tmp_path, "good")), "--output", str(after)]) == 0
    capsys.readouterr()
    assert interleave(common + ["replay", str(before / "witness.json"), "--runs", "3", "--output", str(tmp_path / "again"), "--progress"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["observed_reproduction_rate"] == "3/3"
    assert "Replay attempt 1 started" in captured.err and "Replay attempt 3: reproduced" in captured.err
    assert interleave(["audit", str(before / "report.json")]) == 0
    assert interleave(["compare", str(before / "report.json"), str(after / "report.json"), "--output", str(tmp_path / "comparison")]) == 0
    assert (tmp_path / "comparison/comparison.html").is_file()
    assert '../before/report.html' in (tmp_path / "comparison/comparison.html").read_text()
    assert interleave(["compare", str(before / "report.json"), str(before / "report.json")]) == 1
    assert interleave(["compare", str(after / "report.json"), str(before / "report.json")]) == 2
