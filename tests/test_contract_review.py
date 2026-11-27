"""Audited workbench exports from actual host process executions."""
import json
from pathlib import Path
import re
import shutil
import pytest
from interleave.cli import main
from interleave.contract_review import _reduced_finding, write_contract_review
from interleave.recovery_search import predicate
from interleave.engine import Campaign
from interleave.process_backend import ProcessBackend
from interleave.recovery_search import context, replay, run

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def executions(tmp_path_factory):
    root=tmp_path_factory.mktemp("contract-review")
    policy=json.loads((ROOT/"examples/recovery-contracts/fresh-samples.json").read_text())
    with ProcessBackend(ROOT/"build") as backend:
        assert run(Campaign("gateway","faulty"),backend,context(policy),root/"before",lambda _:None)==1
        witness=json.loads((root/"before/witness.json").read_text())
        assert replay(witness,backend,3,root/"before",lambda _:None)==0
        assert run(Campaign("gateway","fixed"),backend,context(policy),root/"after",lambda _:None)==0
        state=dict(policy,flows=[dict(stream="samples",consumer="reader",semantics="latest-state")])
        assert run(Campaign("gateway","fixed"),backend,context(state),root/"other",lambda _:None)==0
    return root


def test_contract_review_preserves_bytes_and_uses_actual_policy_and_replay(executions,tmp_path,capsys):
    before,after=executions/"before/report.json",executions/"after/report.json"
    out=tmp_path/"review"
    assert main(["review",str(before),"--candidate",str(after),"--output",str(out)])==0
    html=(out/"index.html").read_text()
    data=json.loads(re.search(r'id="review-data">(.*?)</script>',html,re.S)[1])
    assert data["kind"]=="contract-review" and data["confirmed"] is True
    assert data["replay"]["reproduction_rate"]=="3/3"
    assert data["before"]["recovery_context"]["contract"]["flows"][0]["delivery"]=="at-most-once"
    assert data["finding_execution"] == "reduced"
    assert data["finding"]["sequence"] == data["before"]["reduction"]["trial"]["recovery_assessment"]["violations"][0]["sequence"]
    assert (out/"evidence/before/report.json").read_bytes()==before.read_bytes()
    assert "/* REVIEW_JS */" not in html and "cdn." not in html
    saved=(out/"index.html").read_bytes()
    with pytest.raises(ValueError,match="not empty"):
        write_contract_review(before,after,out)
    assert (out/"index.html").read_bytes()==saved


def test_contract_review_cannot_mix_different_valid_product_promises(executions,tmp_path):
    with pytest.raises(ValueError,match="identical policy"):
        write_contract_review(executions/"before/report.json",executions/"other/report.json",tmp_path/"out")
    assert not (tmp_path/"out").exists()


def test_absent_replay_is_explicit_in_the_review(executions,tmp_path):
    source=tmp_path/"input";shutil.copytree(executions/"before",source)
    (source/"replay.json").unlink()
    out=tmp_path/"review"
    write_contract_review(source/"report.json",executions/"after/report.json",out)
    data=json.loads(re.search(r'id="review-data">(.*?)</script>',(out/"index.html").read_text(),re.S)[1])
    assert data["replay"] is None
    assert not (out/"evidence/before/replay.json").exists()


def test_contract_review_does_not_turn_missing_records_into_success(executions,tmp_path):
    source=tmp_path/"after";shutil.copytree(executions/"after",source)
    (source/"trials.jsonl").write_text("")
    with pytest.raises(ValueError,match="consistent"):
        write_contract_review(executions/"before/report.json",source/"report.json",tmp_path/"out")
    assert not (tmp_path/"out").exists()


def test_an_interrupted_export_never_leaves_a_ready_entry_page(executions,tmp_path,monkeypatch):
    original=Path.write_text
    def write(path,*args,**kwargs):
        if path.name=="manifest.json":
            raise OSError("Controlled export write failure")
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path,"write_text",write)
    with pytest.raises(OSError,match="Controlled export"):
        write_contract_review(executions/"before/report.json",executions/"after/report.json",tmp_path/"out")
    assert not (tmp_path/"out/index.html").exists()
    assert (tmp_path/"out/evidence/before/report.json").is_file()


def test_explanation_uses_reduced_sample_and_fence_for_the_same_receiver_rule():
    original = dict(stream="samples", consumer="reader", rule="pre_fence_delivery", sequence=9,
                    publisher_fence=dict(lower=11, upper=11))
    selected = dict(original, sequence=10, publisher_fence=dict(lower=12, upper=12))
    before = dict(failure=dict(violations=[dict(original, contract_rule=original["rule"], rule=predicate(original))]),
                  reduction=dict(trial=dict(recovery_assessment=dict(violations=[
                      dict(selected, consumer="another-reader"), dict(selected, rule="payload_changed"), selected]))))
    finding = _reduced_finding(before)
    assert finding["sequence"] == 10 and finding["publisher_fence"] == dict(lower=12, upper=12)
    assert finding["consumer"] == "reader" and finding["contract_rule"] == "pre_fence_delivery"
    assert before["failure"]["violations"][0]["sequence"] == 9
    before["reduction"]["trial"]["recovery_assessment"]["violations"].pop()
    with pytest.raises(ValueError, match="selected receiver/rule"):
        _reduced_finding(before)
