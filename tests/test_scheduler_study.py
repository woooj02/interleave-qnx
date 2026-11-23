import json
from pathlib import Path
import shutil

import pytest

from interleave.cli import main
from interleave.engine import Campaign
from interleave.evidence import EvidenceError, _Files, _trial
from interleave.process_backend import ProcessBackend
from interleave.sampling import MASK, POLICY, SplitMix64
from interleave.study import audit_study, compare_schedulers

ROOT = Path(__file__).resolve().parents[1]


def test_portable_rng_matches_published_splitmix_stream_and_handles_rejection():
    stream = SplitMix64(0)
    assert [stream.next() for _ in range(3)] == [16294208416658607535, 7960286522194355700, 487617019471545679]
    stream = SplitMix64(0)
    values = iter([0, 2])  # For size 3, zero is rejected rather than biased.
    stream.next = lambda: next(values)
    assert stream.index(3) == 2


@pytest.mark.parametrize("seed", [0, 1, 7, MASK])
@pytest.mark.parametrize("scenario", ["gateway", "registry"])
def test_actual_target_sampling_obeys_the_portable_policy_and_replays_its_order(seed, scenario):
    campaign = Campaign(scenario, "faulty")
    with ProcessBackend(ROOT / "build") as backend:
        observed = backend.run(campaign, 2, {}, sampling_seed=seed)
        assert observed["status"] == "complete" and observed["completion_policy"] == POLICY
        issues, _ = _trial(observed, observed, campaign, 2, {}, 0, "sample", observed["runner_sha256"])
        constraints = {i: d["actor"] for i, d in enumerate(observed["decisions"])}
        replay = backend.run(campaign, 2, constraints)
        from interleave.contracts import violations
        assert replay["status"] == "complete" and violations(replay) == issues
        assert [(d["actor"], d["checkpoint"]) for d in replay["decisions"]] == [(d["actor"], d["checkpoint"]) for d in observed["decisions"]]


@pytest.mark.parametrize("seed", [True, -1, MASK + 1, 1.0, "7"])
def test_sampling_rejects_invalid_seeds_before_opening_a_session(seed):
    with ProcessBackend(ROOT / "build") as backend:
        with pytest.raises(ValueError, match="uint64"):
            backend.run(Campaign("registry", "faulty"), 2, {}, sampling_seed=seed)
        assert not backend.sessions


@pytest.mark.parametrize("seed", [True, -1, MASK + 1, 1.0, "7"])
def test_native_sampling_manifest_rejection_preserves_the_service(seed):
    campaign = Campaign("registry", "fixed")
    with ProcessBackend(ROOT / "build") as backend:
        session = backend.session(campaign)
        with pytest.raises(ValueError, match="rejected"):
            session.request("trial", scenario="registry", contract="rollback-complete", trial_id=1,
                bound=2, max_grants=32, max_restarts=0, restart_at=0, constraints={}, timeout_ms=1000, sampling_seed=seed)
        assert backend.run(campaign, 0, {})["status"] == "complete"
        assert backend.sessions["fixed"] is session


@pytest.fixture(scope="module")
def study(tmp_path_factory):
    path = tmp_path_factory.mktemp("study-parent") / "study"
    with ProcessBackend(ROOT / "build") as backend:
        result = compare_schedulers(Campaign("registry", "faulty"), backend, path, repeats=6, budget=16, seed=0, warmup=1)
    assert result["summary"]["bounded"]["discovery_rate"] == "6/6"
    return path


def test_study_keeps_censored_runs_and_balances_method_order(study):
    report = json.loads((study / "report.json").read_text())
    assert len({tuple(order) for order in report["configuration"]["method_order"]}) == 6
    normal = report["summary"]["normal"]
    assert normal["discovery_rate"] == "0/6" and normal["first_failure_trials_p50_when_found"] is None
    assert normal["sampled_without_violation_runs"] == 6 and normal["bounded_clean_runs"] == 0
    assert normal["first_failure_trials_all"] == [None] * 6
    assert audit_study(study / "report.json")["passed"]
    html = (study / "report.html").read_text()
    assert "First-hit medians include only runs" in html and "uncontrolled OS stress testing" in html


@pytest.mark.parametrize("change", ["seed", "policy", "counts", "budget", "target", "empty", "timing", "missing_repeat"])
def test_study_audit_rejects_unsupported_comparison_claims(study, tmp_path, change):
    output = tmp_path / "copy"; shutil.copytree(study, output)
    path = output / "report.json"
    report = json.loads(path.read_text())
    if change in {"seed", "policy", "empty"}:
        journal = output / "repeat-000/random/trials.jsonl"
        events = [json.loads(line) for line in journal.read_text().splitlines()]
        if change == "seed": events[0]["sampling_seed"] += 1
        elif change == "policy": events[0]["trial"]["decisions"][0]["selection"] = "completion_policy"
        journal.write_text("" if change == "empty" else "".join(json.dumps(event) + "\n" for event in events))
    elif change == "counts": report["summary"]["normal"]["bounded_clean_runs"] = 6
    elif change == "budget": report["configuration"]["trial_budget_per_method"] = 1
    elif change == "target": report["identity"]["target"]["release"] = "another-release"
    elif change == "missing_repeat": report["blocks"].pop()
    else:
        block = output / "repeat-000/normal/block.json"
        data = json.loads(block.read_text()); data["elapsed_seconds"] = 0; block.write_text(json.dumps(data))
    path.write_text(json.dumps(report))
    result = audit_study(path)
    assert not result["passed"] and result["issues"]


@pytest.mark.parametrize("budget", [1, 2, 8, 21])
def test_a_trial_censored_bounded_search_does_not_claim_a_repair(tmp_path, budget):
    with ProcessBackend(ROOT / "build") as backend:
        report = compare_schedulers(Campaign("registry", "fixed"), backend, tmp_path / "limited", repeats=1, budget=budget, warmup=0)
    bounded = next(b for b in report["blocks"] if b["method"] == "bounded")
    assert bounded["status"] == "inconclusive" and bounded["termination"] == "trial_budget"
    assert report["summary"]["bounded"]["bounded_clean_runs"] == 0
    assert audit_study(tmp_path / "limited/report.json")["passed"]


def test_only_exhaustive_method_gets_a_bounded_clean_result(tmp_path):
    with ProcessBackend(ROOT / "build") as backend:
        report = compare_schedulers(Campaign("registry", "fixed"), backend, tmp_path / "fixed", repeats=1, budget=24, warmup=0)
    assert report["summary"]["bounded"]["bounded_clean_runs"] == 1
    assert all(report["summary"][method]["sampled_without_violation_runs"] == 1 for method in ("random", "normal"))


def test_cli_study_and_audit_do_not_overwrite_historical_records(tmp_path, capsys):
    output = tmp_path / "cli"
    command = ["--build-dir", str(ROOT / "build"), "compare-schedulers", str(ROOT / "campaigns/registry_faulty.yaml"),
               "--output", str(output), "--repeats", "1", "--trials", "8", "--warmup", "0"]
    assert main(command) == 0
    capsys.readouterr()
    original = (output / "report.json").read_bytes()
    assert main(command) == 2
    assert (output / "report.json").read_bytes() == original
    assert main(["audit-schedulers", str(output / "report.json")]) == 0


def test_repeated_journal_reads_detect_a_changed_artifact(tmp_path):
    journal = tmp_path / "events.jsonl"
    journal.write_text('{"event":1}\n')
    files = _Files(tmp_path)
    assert list(files.journal("events.jsonl")) == [{"event": 1}]
    journal.write_text('{"event":2}\n')
    with pytest.raises(EvidenceError, match="changed"):
        list(files.journal("events.jsonl"))


def test_projection_comparison_matches_fresh_processes_without_relying_on_ids_or_timings(study, tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("projection_comparison", ROOT / "tools/compare_scheduler_projections.py")
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    other = tmp_path / "independent-execution"
    with ProcessBackend(ROOT / "build") as backend:
        compare_schedulers(Campaign("registry", "faulty"), backend, other, repeats=6, budget=16, seed=0, warmup=1)
    result = module.compare(study / "report.json", other / "report.json")
    assert result["passed"] and result["matched_trials_including_reduction"] > 96
    assert "Excludes OS scheduling" in result["scope"]


def test_projection_comparison_rejects_different_matched_experiments(study, tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("projection_comparison", ROOT / "tools/compare_scheduler_projections.py")
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    other = tmp_path / "different-experiment"
    with ProcessBackend(ROOT / "build") as backend:
        compare_schedulers(Campaign("registry", "faulty"), backend, other, repeats=6, budget=16, seed=1, warmup=1)
    with pytest.raises(ValueError, match="Matching configuration"):
        module.compare(study / "report.json", other / "report.json")
