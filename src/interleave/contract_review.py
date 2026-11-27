"""Offline product review for matching contract-guided search and repair runs."""
import hashlib
import json
from pathlib import Path

from .evidence import _Files
from .recovery import need
from .recovery_search import audit, check_header, compatible, matching_inputs, predicate
from .review import web_safe, write_snapshot


def _reduced_finding(before):
    original = before["failure"]["violations"][0]
    # Reduction preserves the receiver/rule, not its incidental sample or fence.
    # Explain the execution that the timeline actually displays.
    reduced_findings = before["reduction"]["trial"]["recovery_assessment"]["violations"]
    selected = next((row for row in reduced_findings if predicate(row) == original["rule"]), None)
    need(selected is not None, "Reduced execution lacks the selected receiver/rule")
    return dict(selected, contract_rule=selected["rule"], rule=predicate(selected))


def write_contract_review(before_path: Path, candidate_path: Path, output: Path):
    before_path, candidate_path, output = before_path.resolve(), candidate_path.resolve(), output.resolve()
    evidence, reports, audits = {}, {}, {}
    for label, path in (("before", before_path), ("candidate", candidate_path)):
        root = path.parent
        need(output != root and not root.is_relative_to(output), "Choose a separate review output directory")
        checked = audit(path)
        need(checked["passed"], "Contract review requires consistent search records: " + str(checked["issues"][:1]))
        files = _Files(root)
        for name, expected in checked["artifacts_sha256"].items():
            raw = files.path(name).read_bytes()
            need(hashlib.sha256(raw).hexdigest() == expected, "Search evidence changed after review audit")
            evidence[f"{label}/{'report.json' if name == path.name else name}"] = raw
        report = json.loads(evidence[f"{label}/report.json"])
        check_header(report, "recovery-search")
        reports[label], audits[label] = report, checked
    before, candidate = reports["before"], reports["candidate"]
    compatible(before, candidate)
    matching_inputs(audits["before"],audits["candidate"])
    need(before.get("status") == "failure" and before.get("reduction"), "Contract walkthrough requires a discovered and reduced baseline failure")
    finding = _reduced_finding(before)
    replay_raw = evidence.get("before/replay.json")
    replay = json.loads(replay_raw) if replay_raw else None
    confirmed = candidate["status"] == "clean_within_bounds"
    data = dict(schema_version=1, kind="contract-review", platform=before["platform"], before=before, candidate=candidate,
                witness=json.loads(evidence["before/witness.json"]), replay=replay,
                finding=finding, finding_execution="reduced", confirmed=confirmed,
                audit=dict(passed=True, cases=audits, scope="Matching recorded search, reduction and any colocated replay; no new target execution"),
                evidence_sha256={name:hashlib.sha256(raw).hexdigest() for name,raw in evidence.items()})
    return write_snapshot(web_safe(data), evidence, output, "contract_review.js")
