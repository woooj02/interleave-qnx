"""Live C++ process tests. Host execution is not native QNX evidence."""
from pathlib import Path
import json
import shutil
import pytest
from interleave.engine import Campaign
from interleave.process_backend import ProcessBackend
from interleave.recovery_search import audit, compare, context, matching_inputs, predicate, run
from test_recovery_semantics import observation, policy

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def backend():
    with ProcessBackend(ROOT / "build") as value:
        yield value


def test_declared_contract_drives_live_search_and_exhaustive_repair(backend, tmp_path):
    value = context(policy())
    assert run(Campaign("gateway", "faulty"), backend, value, tmp_path/"before", lambda _: None) == 1
    old = json.loads((tmp_path/"before/report.json").read_text())
    assert old["search_necessity_gate"] is True and old["failure"]["bound"] == 1
    assert old["kind"] == "recovery-search" and old["failure"]["trial"]["recovery_assessment"]["status"] == "violation"
    reduction = old["reduction"]
    assert reduction["after"]["constraints"] < reduction["before"]["constraints"]
    assert reduction["after"]["restarts"] == 1 and reduction["fault_candidates_rechecked"] == 1
    assert old["failure"]["violations"][0]["rule"] == reduction["failure_rule"]
    assert old["failure"]["violations"][0]["contract_rule"] == "pre_fence_delivery"
    journal = [json.loads(line) for line in (tmp_path/"before/trials.jsonl").read_text().splitlines()]
    candidates = [row for row in journal if row["phase"].startswith("reduce_")]
    assert len(candidates) == reduction["candidates_rechecked"]
    assert all(not row["accepted"] or row["trial"]["recovery_assessment"]["status"] == "violation" for row in candidates)
    fault_control = next(row for row in candidates if row["phase"] == "reduce_fault")
    assert fault_control["accepted"] is False
    assert "required_event_missing" in {v["rule"] for v in fault_control["trial"]["recovery_assessment"]["violations"]}
    assert "pre_fence_delivery" not in {v["rule"] for v in fault_control["trial"]["recovery_assessment"]["violations"]}
    assert run(Campaign("gateway", "fixed"), backend, value, tmp_path/"after", lambda _: None) == 0
    fixed = json.loads((tmp_path/"after/report.json").read_text())
    assert fixed["total_trials"] == 45 and fixed["levels"][-1]["status"] == "complete"


def test_a_policy_requiring_history_changes_the_actual_live_search_result(backend, tmp_path):
    assert run(Campaign("gateway", "fixed"), backend, context(policy("buffered-events")), tmp_path/"history", lambda _: None) == 1
    report = json.loads((tmp_path/"history/report.json").read_text())
    assert report["failure"]["bound"] == 0 and report["search_necessity_gate"] is False
    assert "buffered_events_missing" in {v["contract_rule"] for v in report["failure"]["violations"]}


def test_uncertain_contract_result_stops_search_instead_of_becoming_a_pass(backend, tmp_path):
    contract, reference = policy(), observation((12,))
    contract["flows"][0]["isolated"] = True
    reference["consumer"]["complete"] = False
    assert run(Campaign("gateway", "fixed"), backend, context(contract, reference), tmp_path/"unknown", lambda _: None) == 2
    report = json.loads((tmp_path/"unknown/report.json").read_text())
    assert report["status"] == "inconclusive" and report["total_trials"] == 1
    assert report["inconclusive_trial"]["status"] == "recovery_inconclusive"
    assert audit(tmp_path/"unknown/report.json")["passed"] is True


def test_replay_predicate_distinguishes_the_same_rule_on_different_receivers():
    finding = dict(stream="samples", consumer="left", rule="payload_changed")
    assert predicate(finding) != predicate(dict(finding, consumer="right"))


def test_public_cli_replays_the_pinned_data_contract_twenty_times(tmp_path, capsys):
    from interleave.cli import main
    contract = tmp_path/"contract.json"
    contract.write_text(json.dumps(policy()))
    common = ["--build-dir", str(ROOT/"build"), "--backend", "process"]
    output = tmp_path/"found"
    assert main(common+["run", str(ROOT/"campaigns/gateway_faulty.yaml"), "--recovery-contract", str(contract), "--output", str(output)]) == 1
    witness_path = output/"witness.json"
    assert main(common+["replay", str(witness_path)]) == 0
    replay = json.loads((output/"replay.json").read_text())
    assert replay["reproduction_rate"] == "20/20" and replay["kind"] == "recovery-replay"
    assert audit(output/"report.json")["passed"] is True
    saved = (output/"replay.json").read_bytes()
    assert main(common+["replay", str(witness_path)]) == 2
    assert (output/"replay.json").read_bytes() == saved
    witness = json.loads(witness_path.read_text())
    witness["recovery_context"]["contract"]["flows"][0]["delivery"] = "at-least-once"
    witness_path.write_text(json.dumps(witness))
    assert main(common+["replay", str(witness_path), "--output", str(tmp_path/"changed")]) == 2
    assert not (tmp_path/"changed").exists()


def test_repair_gate_requires_a_violation_and_the_same_complete_contract_scope(backend, tmp_path):
    from interleave.cli import main
    for name, variant, value in (("before", "faulty", context(policy())), ("after", "fixed", context(policy())),
                                  ("other-policy", "fixed", context(policy("latest-state")))):
        run(Campaign("gateway", variant), backend, value, tmp_path/name, lambda _: None)
    before, after = tmp_path/"before/report.json", tmp_path/"after/report.json"
    assert audit(before)["passed"] is True and audit(after)["passed"] is True
    assert main(["compare", str(before), str(after), "--output", str(tmp_path/"comparison")]) == 0
    assert json.loads((tmp_path/"comparison/comparison.json").read_text())["repair_confirmed_within_bounds"] is True
    assert compare(after, after) == 2  # Two passing runs do not establish a repair.
    assert main(["compare", str(before), str(tmp_path/"other-policy/report.json")]) == 2
    assert main(["audit", str(before)]) == 0


def test_inconsistent_records_cannot_supply_a_green_repair_gate(backend, tmp_path):
    for name, variant in (("before", "faulty"), ("after", "fixed")):
        run(Campaign("gateway", variant), backend, context(policy()), tmp_path/name, lambda _: None)
    clean = tmp_path/"after/report.json"
    for change in ("assessment", "frontier"):
        damaged = tmp_path/change
        shutil.copytree(tmp_path/"before" if change == "assessment" else tmp_path/"after", damaged)
        journal = damaged/"trials.jsonl"
        rows = [json.loads(line) for line in journal.read_text().splitlines()]
        if change == "assessment":
            row = next(row for row in rows if row["phase"] == "search" and row["trial"]["recovery_assessment"]["status"] == "violation")
            row["trial"]["recovery_assessment"]["status"] = "clean"
        else:
            rows.pop(0)
        journal.write_text("".join(json.dumps(row)+"\n" for row in rows))
        assert audit(damaged/"report.json")["passed"] is False
        with pytest.raises(ValueError, match="consistent search evidence"):
            compare(damaged/"report.json", clean, tmp_path/(change+"-comparison"))
        assert not (tmp_path/(change+"-comparison")).exists()


def test_matching_contracts_do_not_make_changed_publisher_workloads_comparable():
    def evidence(inputs):
        return dict(cases=[dict(publisher_inputs_sha256=inputs)])
    matching_inputs(evidence(['a']),evidence(['a']))
    for inputs in ([],['b'],['a','b']):
        with pytest.raises(ValueError,match="publisher input"):
            matching_inputs(evidence(['a']),evidence(inputs))
