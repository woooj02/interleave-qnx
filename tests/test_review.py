import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from interleave.cli import main
from interleave.review import write_review

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def acceptance(tmp_path_factory):
    output = tmp_path_factory.mktemp("review-acceptance")
    subprocess.run([sys.executable, str(ROOT / "tools/validate.py"), "--local", "--runs", "3",
                    "--output", str(output)], cwd=ROOT, check=True, capture_output=True, timeout=30)
    return output


def test_review_uses_actual_replay_count_and_preserves_raw_evidence(acceptance, tmp_path, capsys):
    output = tmp_path / "review"
    assert main(["review", str(acceptance), "--output", str(output)]) == 0
    assert json.loads(capsys.readouterr().out)["platform"] == "posix-process"
    html = (output / "index.html").read_text()
    data = json.loads(re.search(r'id="review-data">(.*?)</script>', html, re.S)[1])
    assert data["cases"]["gateway"]["replay"]["reproduction_rate"] == "3/3"
    assert data["cases"]["gateway"]["replay"]["requested_runs"] == 3
    source = acceptance / "gateway-faulty/report.json"
    assert (output / "evidence/gateway-faulty/report.json").read_bytes() == source.read_bytes()
    assert "/* REVIEW_JS */" not in html and "/* REVIEW_CSS */" not in html
    assert "cdn." not in html and "fonts.googleapis" not in html


@pytest.mark.parametrize("file,field,value", [
    ("gateway-faulty/replay.json", "runner_sha256", "0" * 64),
    ("gateway-fixed/report.json", "platform", "qnx"),
    ("registry-faulty/replay.json", "reproduced_runs", 0),
    ("acceptance.json", "passed", False),
])
def test_review_rejects_mixed_or_inconsistent_evidence(acceptance, tmp_path, file, field, value):
    source = tmp_path / "input"
    shutil.copytree(acceptance, source)
    path = source / file
    data = json.loads(path.read_text()); data[field] = value
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        write_review(source, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_review_recomputes_predicate_instead_of_trusting_replay_flag(acceptance, tmp_path):
    source = tmp_path / "input"; shutil.copytree(acceptance, source)
    path = source / "gateway-faulty/replay.json"
    data = json.loads(path.read_text()); data["trials"][0]["reproduced"] = False
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="predicate"):
        write_review(source, tmp_path / "out")


def test_review_rejects_a_matching_but_obsolete_contract_checker(acceptance, tmp_path):
    source = tmp_path / "input"; shutil.copytree(acceptance, source)
    for variant in ["faulty", "fixed"]:
        path = source / ("gateway-" + variant) / "report.json"
        data = json.loads(path.read_text()); data["checker_sha256"] = "0" * 64
        path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="checker"):
        write_review(source, tmp_path / "out")


def test_review_keeps_full_width_ids_and_script_text_inert(acceptance, tmp_path):
    source = tmp_path / "input"; shutil.copytree(acceptance, source)
    path = source / "gateway-faulty/report.json"
    data = json.loads(path.read_text())
    # Free-form metadata is permitted, but execution records must keep matching
    # their journal. Exercise browser encoding without corrupting that evidence.
    data["review_notes"] = {"receive_handle": 4613374872582684675,
                            "checkpoint": '</script><script>window.injected=true</script>'}
    path.write_text(json.dumps(data))
    write_review(source, tmp_path / "out")
    html = (tmp_path / "out/index.html").read_text()
    assert '</script><script>window.injected=true</script>' not in html
    data = json.loads(re.search(r'id="review-data">(.*?)</script>', html, re.S)[1])
    assert data["cases"]["gateway"]["faulty"]["review_notes"]["receive_handle"] == "4613374872582684675"


def test_review_rejects_missing_raw_journal_without_partial_output(acceptance, tmp_path):
    source = tmp_path / "input"; shutil.copytree(acceptance, source)
    (source / "gateway-faulty/trials.jsonl").unlink()
    with pytest.raises(ValueError, match="raw evidence"):
        write_review(source, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_review_does_not_overwrite_an_acceptance_bundle(acceptance):
    with pytest.raises(ValueError, match="separate"):
        write_review(acceptance, acceptance)


@pytest.mark.parametrize("corruption", ["incomplete_fixed_example", "empty_journals", "replay_denominator", "missing_bound"])
def test_review_rejects_plausible_but_unsupported_success_claims(acceptance, tmp_path, corruption):
    source = tmp_path / "input"; shutil.copytree(acceptance, source)
    if corruption == "empty_journals":
        for path in source.glob("*/trials.jsonl"):
            path.write_text("")
    else:
        path = source / ("gateway-faulty/replay.json" if corruption == "replay_denominator" else "gateway-fixed/report.json")
        data = json.loads(path.read_text())
        if corruption == "incomplete_fixed_example":
            data["sample_passing_trial"]["status"] = "control_timeout"
        elif corruption == "replay_denominator":
            data["completed_runs"] = 0
        else:
            data["levels"] = data["levels"][:1]
        path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        write_review(source, tmp_path / "out")
    assert not (tmp_path / "out").exists()
