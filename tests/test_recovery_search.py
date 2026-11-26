"""Live C++ process tests. Host execution is not native QNX evidence."""
from pathlib import Path
import json
import pytest
from interleave.engine import Campaign
from interleave.process_backend import ProcessBackend
from interleave.recovery_search import context, predicate, run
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


def test_replay_predicate_distinguishes_the_same_rule_on_different_receivers():
    finding = dict(stream="samples", consumer="left", rule="payload_changed")
    assert predicate(finding) != predicate(dict(finding, consumer="right"))
