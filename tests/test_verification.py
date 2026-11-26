"""Actual host workflow checks; controlled error stubs never claim execution."""
import json
from pathlib import Path
import pytest
from interleave.cli import main
from interleave.engine import Campaign
from interleave.process_backend import ProcessBackend
from interleave.recovery_search import context
from interleave.verification import verify

ROOT=Path(__file__).resolve().parents[1]
POLICY=ROOT/"examples/recovery-contracts/fresh-samples.json"


def test_one_public_command_checks_the_same_contract_and_preserves_prior_output(tmp_path,capsys):
    output=tmp_path/"gate"
    args=["--build-dir",str(ROOT/"build"),"verify",str(ROOT/"campaigns/gateway_faulty.yaml"),
          str(ROOT/"campaigns/gateway_fixed.yaml"),"--recovery-contract",str(POLICY),"--runs","3","--output",str(output)]
    assert main(args)==0
    summary=json.loads(capsys.readouterr().out)
    assert summary["status"]=="repair_confirmed_within_bounds" and summary["reproduction_rate"]=="3/3"
    assert summary["review_entry"]=="review/index.html"
    state=json.loads((output/"verification.json").read_text())
    assert [row["stage"] for row in state["stages"]]==["search","replay","candidate","compare","review"]
    assert all(row["status"]=="complete" and (output/row["log"]).is_file() for row in state["stages"])
    saved={p.relative_to(output):p.read_bytes() for p in output.rglob('*') if p.is_file()}
    assert main(args)==2
    assert saved=={p.relative_to(output):p.read_bytes() for p in output.rglob('*') if p.is_file()}


@pytest.mark.parametrize("variant,code,reason",[("faulty",1,"candidate_still_violates_contract"),("fixed",2,"candidate_scope_incomplete")])
def test_unfixed_or_unfinished_candidate_never_becomes_a_green_gate(tmp_path,variant,code,reason):
    value=context(json.loads(POLICY.read_text()))
    bounds=dict(max_trials=8) if variant=="fixed" else {}
    with ProcessBackend(ROOT/"build") as backend:
        assert verify(Campaign("gateway","faulty",**bounds),Campaign("gateway",variant,**bounds),backend,value,tmp_path/"gate",runs=2,progress=lambda _:None)==code
    state=json.loads((tmp_path/"gate/verification.json").read_text())
    assert state["status"] in {"candidate_violation","inconclusive"} and state["reason"]==reason
    assert (tmp_path/"gate/review/index.html").is_file()


def test_a_clean_baseline_stops_before_replay_and_candidate(tmp_path):
    value=context(json.loads(POLICY.read_text()))
    with ProcessBackend(ROOT/"build") as backend:
        assert verify(Campaign("gateway","fixed"),Campaign("gateway","fixed"),backend,value,tmp_path/"gate",runs=2,progress=lambda _:None)==2
    state=json.loads((tmp_path/"gate/verification.json").read_text())
    assert state["reason"]=="baseline_contains_no_violation" and len(state["stages"])==1
    assert not (tmp_path/"gate/candidate").exists()


def test_interruption_preserves_a_complete_search_and_reports_no_success(tmp_path,monkeypatch):
    import interleave.verification as module
    def stop(*args,**kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr(module,"replay",stop)
    with ProcessBackend(ROOT/"build") as backend:
        assert verify(Campaign("gateway","faulty"),Campaign("gateway","fixed"),backend,context(json.loads(POLICY.read_text())),tmp_path/"gate",runs=2,progress=lambda _:None)==2
    state=json.loads((tmp_path/"gate/verification.json").read_text())
    assert state["status"]=="inconclusive" and state["stages"][-1]["status"]=="interrupted"
    assert (tmp_path/"gate/before/report.json").is_file() and not (tmp_path/"gate/candidate").exists()


def test_incompatible_scopes_are_rejected_before_output_or_execution(tmp_path):
    with pytest.raises(ValueError,match="identical campaign"):
        verify(Campaign("gateway","faulty"),Campaign("gateway","fixed",max_preemptions=1),object(),
               context(json.loads(POLICY.read_text())),tmp_path/"gate",runs=2,progress=lambda _:None)
    assert not (tmp_path/"gate").exists()
