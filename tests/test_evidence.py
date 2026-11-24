import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from interleave.cli import main
from interleave.evidence import audit_acceptance, audit_report

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
    output = tmp_path_factory.mktemp("evidence-audit") / "acceptance"
    subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), "--local", "--runs", "3", "--output", str(output)],
                   cwd=ROOT, capture_output=True, check=True, timeout=30)
    return output


def test_audit_reconstructs_every_scope_replay_and_timing_sample(evidence, tmp_path, capsys):
    result = audit_acceptance(evidence)
    assert result["passed"] and result["issues"] == []
    assert len(result["artifacts_sha256"]) == 15
    repaired = next(c for c in result["cases"] if c["case"] == "gateway-fixed")
    assert repaired["search_trials"] == 45 and repaired["complete_bounds"] == [0, 1, 2]
    assert result["benchmark"]["runs"] == 3
    output = tmp_path / "audit.json"
    assert main(["audit", str(evidence), "--output", str(output)]) == 0
    assert json.loads(capsys.readouterr().out)["passed"]
    assert json.loads(output.read_text())["status"] == "consistent"


@pytest.mark.parametrize("corruption", ["omit_branch", "duplicate_trial", "wrong_preemption", "bad_completion", "wrong_constraint",
    "invent_reduction", "wrong_reduction_acceptance", "witness_mismatch", "replay_bounds", "replay_status", "replay_count",
    "timing_quantile", "timing_denominator", "probe_missing", "timing_missing"])
def test_audit_detects_false_supporting_evidence(evidence, tmp_path, corruption):
    root = tmp_path / "input"; shutil.copytree(evidence, root)
    def change(name, operation):
        path = root / name; data = json.loads(path.read_text()); operation(data); path.write_text(json.dumps(data))
    journal = root / "gateway-fixed/trials.jsonl"
    if corruption in {"omit_branch", "duplicate_trial", "wrong_preemption", "bad_completion", "wrong_constraint"}:
        events = [json.loads(line) for line in journal.read_text().splitlines()]
        if corruption == "omit_branch": events.pop(3)
        elif corruption == "duplicate_trial": events.insert(2, events[1])
        elif corruption == "wrong_preemption": events[0]["trial"]["decisions"][0]["preemptions"] = 1
        elif corruption == "bad_completion": events[0]["trial"]["decisions"][0]["selection"] = "constraint"
        else: events[0]["constraints"] = {"0": 1}
        journal.write_text("".join(json.dumps(event) + "\n" for event in events))
    elif corruption == "invent_reduction":
        change("gateway-faulty/report.json", lambda d: d["reduction"]["after"].__setitem__("executed_grants", 7))
    elif corruption == "wrong_reduction_acceptance":
        p = root / "gateway-faulty/trials.jsonl"; lines = [json.loads(line) for line in p.read_text().splitlines()]
        event = next(e for e in lines if e["phase"] == "reduce_constraint")
        event["accepted"] = not event["accepted"]
        p.write_text("".join(json.dumps(e) + "\n" for e in lines))
    elif corruption == "witness_mismatch":
        change("gateway-faulty/witness.json", lambda d: d.__setitem__("constraints", {}))
    elif corruption == "replay_bounds":
        change("gateway-faulty/replay.json", lambda d: d.__setitem__("bound", 2))
    elif corruption == "replay_status":
        change("gateway-faulty/replay.json", lambda d: d.__setitem__("status", "not_reproduced"))
    elif corruption == "replay_count":
        change("gateway-faulty/replay.json", lambda d: d.__setitem__("inconclusive_runs", 1))
    elif corruption == "timing_quantile":
        change("throughput/benchmark.json", lambda d: d.__setitem__("p95_seconds", 0.000000001))
    elif corruption == "timing_denominator":
        change("throughput/benchmark.json", lambda d: d.__setitem__("runs", 999))
    elif corruption == "timing_missing":
        (root / "throughput/benchmark.json").unlink()
    else:
        change("probes.json", lambda d: d["interleave-control-probe"].__setitem__("stale_grant_rejected", False))
    result = audit_acceptance(root)
    assert not result["passed"] and result["issues"]
    assert all("file" in issue and "message" in issue for issue in result["issues"])


def test_audit_handles_missing_input_as_a_structured_inconclusive_result(tmp_path, capsys):
    assert main(["audit", str(tmp_path / "missing")]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "inconsistent_or_incomplete" and result["issues"]


def test_audit_does_not_read_evidence_through_parent_symlinks(evidence, tmp_path):
    root = tmp_path / "input"; shutil.copytree(evidence, root)
    outside = tmp_path / "outside"
    shutil.move(str(root / "gateway-fixed"), outside)
    (root / "gateway-fixed").symlink_to(outside, target_is_directory=True)
    result = audit_acceptance(root)
    assert not result["passed"]
    assert any("links outside" in issue["message"] for issue in result["issues"])


@pytest.mark.parametrize("corruption", ["boolean_bound", "duplicate_member", "nonfinite_number"])
def test_audit_rejects_ambiguous_json_and_scalar_types(evidence, tmp_path, corruption):
    root = tmp_path / "input"; shutil.copytree(evidence, root)
    if corruption == "boolean_bound":
        path = root / "gateway-faulty/witness.json"
        data = json.loads(path.read_text()); data["bound"] = True; path.write_text(json.dumps(data))
    else:
        path = root / "acceptance.json"
        addition = '"passed":false,' if corruption == "duplicate_member" else '"note":NaN,'
        path.write_text("{" + addition + path.read_text().lstrip()[1:])
    assert not audit_acceptance(root)["passed"]


def test_one_campaign_can_be_audited_without_a_project_bundle_or_replay(evidence, tmp_path, capsys):
    path = tmp_path / "one-campaign"
    shutil.copytree(evidence / "registry-faulty", path)
    (path / "replay.json").unlink()
    result = audit_report(path / "report.json")
    assert result["passed"] and result["cases"][0]["subject_status"] == "failure"
    assert main(["audit", str(path / "report.json")]) == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "campaign"


@pytest.mark.parametrize("corruption", ["incomplete_example", "truncated_scope", "empty_journal", "false_violations"])
def test_ci_comparison_never_confirms_a_repair_from_unsupported_claims(evidence, tmp_path, capsys, corruption):
    root = tmp_path / "input"; shutil.copytree(evidence, root)
    if corruption == "empty_journal":
        (root / "gateway-fixed/trials.jsonl").write_text("")
    else:
        path = root / "gateway-fixed/report.json"; data = json.loads(path.read_text())
        if corruption == "incomplete_example": data["sample_passing_trial"]["status"] = "trial_timeout"
        elif corruption == "truncated_scope": data["levels"] = data["levels"][:1]
        else: data["sample_passing_trial"]["observations"]["consumer_samples"][0]["value"] = 999
        path.write_text(json.dumps(data))
    assert main(["compare", str(root / "gateway-faulty/report.json"), str(root / "gateway-fixed/report.json")]) == 2
    assert "audit" in capsys.readouterr().err


def test_ci_comparison_rejects_different_target_contexts(evidence, tmp_path, capsys):
    root = tmp_path / "input"; shutil.copytree(evidence, root)
    path = root / "gateway-fixed/report.json"; data = json.loads(path.read_text())
    def alter(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key == "target" and isinstance(child, dict): child["architecture"] = "another-architecture"
                else: alter(child)
        elif isinstance(value, list):
            for child in value: alter(child)
    alter(data); path.write_text(json.dumps(data))
    journal = root / "gateway-fixed/trials.jsonl"
    events = [json.loads(line) for line in journal.read_text().splitlines()]
    alter(events); journal.write_text("".join(json.dumps(e) + "\n" for e in events))
    assert audit_report(path)["passed"]
    assert main(["compare", str(root / "gateway-faulty/report.json"), str(path)]) == 2
    assert "target identity" in capsys.readouterr().err


def test_legacy_threaded_campaign_is_auditable_without_native_claims(tmp_path, capsys):
    output = tmp_path / "legacy"
    assert main(["--build-dir", str(ROOT / "build"), "--backend", "threaded", "run",
                 str(ROOT / "campaigns/registry_faulty.yaml"), "--output", str(output)]) == 1
    capsys.readouterr()
    result = audit_report(output / "report.json")
    assert result["passed"] and result["platform"] == "host-threaded"
    assert "do not establish process restart or QNX" in result["scope"]
    assert main(["--build-dir", str(ROOT / "build"), "--backend", "threaded", "replay",
                 str(output / "witness.json"), "--runs", "3"]) == 0
    assert audit_report(output / "report.json")["passed"]


def test_auditing_a_failing_candidate_does_not_relabel_it_as_an_inconclusive_comparison(evidence, tmp_path, capsys):
    root = tmp_path / "candidate"; shutil.copytree(evidence / "gateway-faulty", root)
    def relabel(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key == "variant" and child == "faulty": value[key] = "fixed"
                else: relabel(child)
        elif isinstance(value, list):
            for child in value: relabel(child)
    # Synthetic candidate-role metadata around the same retained failing order;
    # this tests role/outcome separation, not another claimed target execution.
    for path in root.glob("*.json"):
        data = json.loads(path.read_text()); relabel(data); path.write_text(json.dumps(data))
    journal = root / "trials.jsonl"
    events = [json.loads(line) for line in journal.read_text().splitlines()]
    relabel(events); journal.write_text("".join(json.dumps(event) + "\n" for event in events))
    assert audit_report(root / "report.json")["passed"]
    assert main(["compare", str(evidence / "gateway-faulty/report.json"), str(root / "report.json")]) == 1
    assert not json.loads(capsys.readouterr().out)["repair_confirmed_within_bounds"]


def test_single_campaign_audit_preserves_a_zero_preemption_failure(evidence, tmp_path):
    from interleave.engine import make_witness
    root = tmp_path / "normal-failure"; root.mkdir()
    original = json.loads((evidence / "registry-faulty/report.json").read_text())
    first = json.loads((evidence / "registry-faulty/trials.jsonl").read_text().splitlines()[0])
    first["trial"]["observations"]["remaining_active_logs"] = 1
    report = dict(original)
    report.pop("sample_passing_trial", None)
    report.update(total_trials=1, search_necessity_gate=False, levels=[{"preemption_bound": 0, "status": "failure_found",
        "trials": 1, "valid_orders": 1, "placements": [{"restart_at": 0, "trials": 1, "valid_orders": 1, "status": "failure_found"}]}])
    constraints = {str(i): d["actor"] for i, d in enumerate(first["trial"]["decisions"])}
    report["failure"] = {"trial_number": 1, "bound": 0, "restart_at": 0,
        "violations": [{"rule": "recovery_complete", "detail": "A transaction log remains active"}],
        "trial": first["trial"], "constraints": constraints}
    counts = {"executed_grants": len(constraints), "constraints": len(constraints), "restarts": 0}
    report["reduction"] = {"status": "no_verified_reduction", "before": counts, "after": counts,
        "constraints": constraints, "trial": first["trial"], "campaign": report["bounds"], "restart_at": 0,
        "failure_rule": "recovery_complete", "candidates_rechecked": 0, "fault_candidates_rechecked": 0}
    (root / "report.json").write_text(json.dumps(report))
    (root / "trials.jsonl").write_text(json.dumps(first) + "\n")
    (root / "witness.json").write_text(json.dumps(make_witness(report)))
    result = audit_report(root / "report.json")
    assert result["passed"] and result["cases"][0]["subject_status"] == "failure"
