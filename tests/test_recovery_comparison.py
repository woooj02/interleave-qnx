"""Finite repair evidence must not silently change traffic or subscription cuts."""
from copy import deepcopy
import json
from pathlib import Path
import re

import pytest

from interleave.cli import main
from interleave.recovery_comparison import assess_pair


def policy(mode="fresh-events", **extra):
    flow = dict(stream="samples", consumer="reader", semantics=mode,
                delivery="at-most-once", ordering="in-order", **extra)
    return dict(schema_version=1, kind="recovery-contract", flows=[flow])


def window(deliveries, cut=11):
    publications = [dict(stream="samples", source_instance=7, sequence=n, value=n*10) for n in (8,9,10,11,12,13)]
    return dict(schema_version=1, kind="recovery-observation",
                publisher=dict(complete=True, publications=publications, sessions=[
                    dict(stream="samples", consumer="reader", session=1, source_instance=7, watermark=cut)]),
                consumer=dict(complete=True, deliveries=[
                    dict(next(row for row in publications if row["sequence"]==n), consumer="reader", session=1) for n in deliveries]))


def test_matching_finite_repair_has_explicitly_limited_scope():
    result=assess_pair(window([9,12]), window([12]), policy())
    assert result["exit_code"]==0 and result["status"]=="observed_repair"
    assert result["before"]["status"]=="violation" and result["candidate"]["status"]=="clean"
    assert "No systematic schedule coverage" in result["scope"]


@pytest.mark.parametrize("mutation,reason",[("traffic","publisher_inputs_differ"),("cut","session_context_differs"),
                                           ("publisher","observation_window_incomplete"),("consumer","observation_window_incomplete")])
def test_candidate_cannot_pass_by_changing_the_question(mutation,reason):
    before,candidate=window([9,13]),window([13])
    if mutation=="traffic":candidate["publisher"]["publications"][0]["value"]=-1
    elif mutation=="cut":candidate["publisher"]["sessions"][0]["watermark"]=12
    else:candidate[mutation]["complete"]=False
    result=assess_pair(before,candidate,policy())
    assert result["exit_code"]==2 and result["reason"]==reason


def test_partial_baseline_is_not_a_complete_matching_workload():
    before=window([9,12]);before["publisher"]["complete"]=False
    assert assess_pair(before,window([12]),policy())["exit_code"]==2


def test_no_baseline_failure_and_unfixed_candidate_have_distinct_outcomes():
    assert assess_pair(window([12]),window([12]),policy())["reason"]=="baseline_contains_no_violation"
    failed=assess_pair(window([9,12]),window([10,12]),policy())
    assert failed["exit_code"]==1 and failed["status"]=="candidate_violation"
    empty=window([])
    assert assess_pair(window([9,12]),empty,policy())["exit_code"]!=0


def test_buffered_contract_uses_its_declared_resume_cursor():
    contract=policy("buffered-events",resume_after=dict(source_instance=7,sequence=8))
    contract["flows"][0]["delivery"]="at-least-once"
    result=assess_pair(window([12,13],11),window([9,10,11,12,13],8),contract)
    assert result["exit_code"]==0  # The fixed cursor is 8 in both assessments.


def test_isolation_reference_keeps_a_session_reset_from_hiding_a_failure():
    contract=policy(isolated=True)
    reference=window([9,10,11,12,13],8)
    before,candidate=window([12,13],11),deepcopy(reference)
    assert assess_pair(before,candidate,contract)["exit_code"]==2
    result=assess_pair(before,candidate,contract,reference)
    assert result["exit_code"]==0
    assert any(row["rule"].startswith("isolated_") for row in result["before"]["violations"])


def test_public_command_preserves_original_documents_and_prior_results(tmp_path,capsys):
    paths={}
    for name,value in dict(before=window([9,12]),candidate=window([12]),contract=policy()).items():
        paths[name]=tmp_path/(name+".json")
        paths[name].write_text(json.dumps(value,indent=3)+"\n")
    output=tmp_path/"repair"
    args=["recovery-compare",str(paths["before"]),str(paths["candidate"]),"--contract",str(paths["contract"]),"--output",str(output)]
    assert main(args)==0
    assert json.loads(capsys.readouterr().out)["status"]=="observed_repair"
    for name,path in paths.items():assert (output/(name+".json")).read_bytes()==path.read_bytes()
    html=(output/"review/index.html").read_text()
    data=json.loads(re.search(r'id="review-data">(.*?)</script>',html,re.S)[1])
    assert data["kind"]=="recovery-window-review" and data["platform"]=="supplied-observations"
    assert data["comparison"]["status"]=="observed_repair"
    assert (output/"review/evidence/before.json").read_bytes()==paths["before"].read_bytes()
    saved={p.relative_to(output):p.read_bytes() for p in output.rglob('*') if p.is_file()}
    assert main(args)==2
    assert saved=={p.relative_to(output):p.read_bytes() for p in output.rglob('*') if p.is_file()}
    assert main(["--target","unused",*args])==2


def test_window_review_preserves_full_width_sequence_values(tmp_path):
    from interleave.recovery_comparison import compare_windows
    ceiling=(1<<64)-1
    before,candidate=window([9,12]),window([12])
    for data in (before,candidate):
        for row in data["publisher"]["publications"]:
            row["sequence"]+=ceiling-13
        for row in data["consumer"]["deliveries"]:
            row["sequence"]+=ceiling-13
        data["publisher"]["sessions"][0]["watermark"]+=ceiling-13
    paths=[]
    for name,value in (("before",before),("candidate",candidate),("contract",policy())):
        p=tmp_path/(name+".json");p.write_text(json.dumps(value));paths.append(p)
    assert compare_windows(*paths,tmp_path/"result")==0
    html=(tmp_path/"result/review/index.html").read_text()
    value=json.loads(re.search(r'id="review-data">(.*?)</script>',html,re.S)[1])
    assert value["observations"]["candidate"]["consumer"]["deliveries"][0]["sequence"]==str(ceiling-1)
    original=json.loads((tmp_path/"result/review/evidence/candidate.json").read_text())
    assert type(original["consumer"]["deliveries"][0]["sequence"]) is int
