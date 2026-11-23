import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from interleave.cli import main
from interleave.evidence import audit_acceptance

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
    output = tmp_path_factory.mktemp("evidence-audit")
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
