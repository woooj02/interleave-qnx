"""Check journal integrity, native transcript semantics and the search frontier."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from .sync import SyncCampaign, digest
from .sync_contract import check, fingerprint, need, same


def audit(report_path: Path):
    report = json.loads(report_path.read_text())
    need(report["scenario"] == "mutex" and report["checker_sha256"] == fingerprint(), "Report checker identity differs")
    campaign = SyncCampaign(**report["bounds"])
    metadata = report["trial_journal"]
    need(metadata["file"] == "trials.jsonl", "Unexpected journal path")
    journal = report_path.parent / "trials.jsonl"
    journal_digest = hashlib.sha256()
    with journal.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            journal_digest.update(block)
    need(journal_digest.hexdigest() == metadata["sha256"], "Journal hash mismatch")
    bound, stack, total, rows = 0, [()], 0, 0
    found, incomplete, retained, reduced_constraints = None, False, None, None
    counts = [0] * (campaign.max_preemptions + 1)
    identity = None
    with journal.open() as stream:
        for line in stream:
            row = json.loads(line)
            rows += 1
            trial = row["trial"]
            need(trial["platform"] == "qnx" and trial["scenario"] == "mutex" and trial["variant"] == campaign.variant,
                 "Journal application label differs")
            need(trial["workers"] == campaign.workers and trial["identity"]["workers"] == campaign.workers and
                 trial["application_name"] == campaign.program and same(trial["identity"]["arguments"], list(campaign.arguments)) and
                 same(trial["identity"]["failure_exits"],list(campaign.failure_exits)) and
                 trial["runner_sha256"] == digest(dict(program=campaign.program, identity=trial["identity"])),
                 "Journal identity or declared worker/input scope differs")
            if identity is None:
                identity = trial["identity"]
            need(same(identity, trial["identity"]), "Application or adapter identity changed")
            constraints = {int(k): v for k, v in row["constraints"].items()}
            need(all(str(k) == str(int(k)) for k in row["constraints"]), "Noncanonical constraint index")
            issues = check(trial, row["bound"], constraints)
            if row["phase"] == "search":
                need(found is None and not incomplete, "Search continued after a terminating result")
                while not stack and bound < campaign.max_preemptions:
                    bound += 1
                    stack = [()]
                need(stack and row["bound"] == bound, "Search skipped or repeated a bound")
                prefix = stack.pop()
                need(constraints == dict(enumerate(prefix)), "Search frontier differs from journal prefix")
                total += 1
                counts[bound] += 1
                need(row["trial_number"] == total, "Trial number mismatch")
                if trial["status"] != "complete":
                    incomplete = True
                elif issues:
                    found = dict(trial=trial, bound=bound, number=total, issues=issues)
                    retained = trial
                    reduced_constraints = {i: d["actor"] for i, d in enumerate(trial["decisions"])}
                else:
                    decisions = trial["decisions"]
                    path = tuple(d["actor"] for d in decisions)
                    for i in range(len(decisions) - 1, len(prefix) - 1, -1):
                        for actor in reversed(decisions[i]["choices"]):
                            if actor != path[i]:
                                stack.append(path[:i] + (actor,))
            else:
                need(found is not None and row["bound"] == found["bound"], "Reduction without a counterexample")
                if row["phase"] == "reduce_batch":
                    need(constraints == {}, "Unexpected batch reduction")
                elif row["phase"] == "reduce_constraint":
                    index = row["removed_index"]
                    need(index in reduced_constraints and constraints == {k: v for k, v in reduced_constraints.items() if k != index}, "Unverified constraint removal")
                else:
                    raise ValueError("Unexpected journal phase")
                accepted = trial["status"] == "complete" and found["issues"][0]["rule"] in {v["rule"] for v in issues}
                need(row["accepted"] is accepted, "Reduction acceptance differs from actual predicate")
                if accepted:
                    retained, reduced_constraints = trial, constraints
    need(rows == metadata["records"] and total == report["total_trials"], "Journal count mismatch")
    need(sum(counts) == sum(level["trials"] for level in report["levels"]), "Report level count mismatch")
    if report["status"] == "clean_within_bounds":
        need(not found and not incomplete and bound == campaign.max_preemptions and not stack,
             "Clean result has an unexplored frontier")
    elif report["status"] == "failure":
        need(found is not None and report["failure"]["bound"] == found["bound"] and
             report["failure"]["trial_number"] == found["number"] and same(report["failure"]["trial"], found["trial"]),
             "Failure report differs from executed trial")
        need(report["search_necessity_gate"] is (found["bound"] > 0), "Necessity gate differs from exhausted lower bounds")
        reduction = report["reduction"]
        need({int(k): v for k, v in reduction["constraints"].items()} == reduced_constraints and same(reduction["trial"], retained),
             "Reduced witness differs from rechecked candidate")
        need(reduction["failure_rule"] == found["issues"][0]["rule"], "Reduction predicate differs")
    else:
        need(report["status"] == "inconclusive", "Unsupported report status")
    return dict(schema_version=1, verified=True, scope="Stored journal/ownership/frontier audit; no new target execution",
                status=report["status"], search_trials=total, checked_records=rows,
                bounded_frontier_exhausted=report["status"] == "clean_within_bounds")
