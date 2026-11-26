"""Reconstruct declared coverage and outcomes from retained execution records.

This checks internal consistency of evidence. It cannot attest that supplied
records came from a trusted machine or cover undeclared operating-system events.
"""
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re

from .contracts import violations
from .engine import Campaign, checker_fingerprint
from .sampling import POLICY, SplitMix64


class EvidenceError(ValueError):
    def __init__(self, file, message):
        self.file, self.message = file, message
        super().__init__(f"{file}: {message}")


def _require(condition, file, message):
    if not condition:
        raise EvidenceError(file, message)


def _integer(value, minimum=0, maximum=(1 << 64) - 1):
    return type(value) is int and minimum <= value <= maximum


def _same(actual, expected):
    return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def _object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate JSON member")
        value[key] = item
    return value


def _nonfinite(_):
    raise ValueError("Nonfinite JSON number")


class _Files:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.hashes = {}

    def path(self, name):
        path = self.root / name
        _require(not path.is_symlink() and path.is_file() and path.resolve().is_relative_to(self.root),
                 name, "Required raw evidence is missing or links outside the bundle")
        return path

    def json(self, name, versioned=True):
        data = self.path(name).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        _require(name not in self.hashes or self.hashes[name] == digest, name, "Artifact changed while auditing")
        self.hashes[name] = digest
        try:
            value = json.loads(data, object_pairs_hook=_object, parse_constant=_nonfinite)
        except (ValueError, UnicodeError):
            raise EvidenceError(name, "Invalid JSON") from None
        _require(isinstance(value, dict), name, "Expected an evidence object")
        if versioned:
            _require(type(value.get("schema_version")) is int and value["schema_version"] == 1,
                     name, "Unsupported evidence schema")
        return value

    def journal(self, name):
        digest = hashlib.sha256()
        with self.path(name).open("rb") as stream:
            for number, line in enumerate(stream, 1):
                digest.update(line)
                try:
                    event = json.loads(line, object_pairs_hook=_object, parse_constant=_nonfinite)
                except (ValueError, UnicodeError):
                    raise EvidenceError(name, f"Invalid journal JSON at line {number}") from None
                _require(isinstance(event, dict), name, f"Invalid journal event at line {number}")
                yield event
        digest = digest.hexdigest()
        _require(name not in self.hashes or self.hashes[name] == digest, name, "Artifact changed while auditing")
        self.hashes[name] = digest


def _constraints(value, file, max_grants, actors):
    _require(isinstance(value, dict), file, "Invalid replay constraints")
    result = {}
    for index, actor in value.items():
        _require(isinstance(index, str) and re.fullmatch(r"0|[1-9][0-9]*", index) is not None,
                 file, "Noncanonical constraint index")
        _require(int(index) < max_grants and _integer(actor, 0, actors - 1), file, "Constraint exceeds the declared domain")
        result[int(index)] = actor
    return result


def _trial(trial, report, campaign, bound, constraints, placement, file, fingerprint=None, *, validator=None):
    _require(isinstance(trial, dict), file, "Missing trial observations")
    _require(type(trial.get("schema_version")) is int and trial["schema_version"] == 1, file, "Unsupported trial schema")
    for field in ("platform", "scenario", "variant", "completion_policy", "source_manifest"):
        _require(_same(trial.get(field), report.get(field)), file, f"Trial {field} differs from its report")
    runner = trial.get("runner_sha256")
    _require(isinstance(runner, str) and re.fullmatch(r"[0-9a-f]{64}", runner) is not None,
             file, "Missing runner fingerprint")
    _require(fingerprint is None or runner == fingerprint, file, "Runner changed within the campaign")
    legacy = report["platform"] == "host-threaded"
    if not legacy:
        _require(_integer(trial.get("trial_id"), 1), file, "Missing process trial identity")
    duration = trial.get("duration_seconds")
    _require(type(duration) in (int, float) and math.isfinite(duration) and duration >= 0,
             file, "Invalid trial duration")
    complete = trial.get("status") == "complete"
    executed = complete or (validator is not None and report.get("kind") == "recovery-search" and
                           trial.get("status") in {"recovery_inconclusive", "oracle_error"} and trial.get("execution_status") == "complete")
    if executed:
        _require(trial.get("trace_available", True) is True, file, "Complete trial has no execution trace")
        for field in ("target", "control_transport", "restart_kind"):
            _require(trial.get(field) == report.get(field), file, f"Trial {field} differs from its report")
    actors = 3 if campaign.scenario == "gateway" else 2
    decisions = trial.get("decisions")
    _require(isinstance(decisions, list) and len(decisions) <= campaign.max_grants, file, "Invalid grant count")
    previous, cost = None, 0
    occurrences = {}
    sampler = None
    if report.get("completion_policy") == POLICY:
        _require(not constraints and _integer(trial.get("sampling_seed")), file, "Invalid random trial manifest")
        sampler = SplitMix64(trial["sampling_seed"])
    for index, decision in enumerate(decisions):
        _require(isinstance(decision, dict), file, "Invalid decision record")
        enabled = decision.get("enabled")
        _require(isinstance(enabled, list) and enabled and all(_integer(a, 0, actors - 1) for a in enabled)
                 and enabled == sorted(set(enabled)), file, "Invalid application-enabled actor domain")
        expected_choices = [a for a in enabled if cost + int(previous in enabled and a != previous) <= bound]
        _require(isinstance(decision.get("choices"), list)
                 and all(_integer(a, 0, actors - 1) for a in decision["choices"])
                 and decision["choices"] == expected_choices, file, "Choices do not match the recorded preemption bound")
        actor = decision.get("actor")
        _require(_integer(actor, 0, actors - 1) and actor in expected_choices, file, "Chosen actor is not eligible")
        expected = (expected_choices[sampler.index(len(expected_choices))] if sampler else
                    constraints.get(index, previous if previous in enabled else min(enabled)))
        _require(actor == expected, file, "Grant does not implement its constraint/completion policy")
        _require(decision.get("selection") == ("random_policy" if sampler else "constraint" if index in constraints else "completion_policy"),
                 file, "Grant origin differs from the supplied manifest")
        cost += int(previous in enabled and actor != previous)
        _require(type(decision.get("preemptions")) is int and decision["preemptions"] == cost,
                 file, "Recorded preemption count differs from the actor order")
        if not legacy or "incarnation" in decision or "occurrence" in decision:
            identity = (actor, decision.get("incarnation"))
            occurrence = decision.get("occurrence")
            _require(_integer(identity[1], 1) and _integer(occurrence) and occurrence > occurrences.get(identity, -1),
                     file, "Checkpoint occurrence/incarnation is invalid")
            occurrences[identity] = occurrence
        if report["platform"] == "qnx":
            _require(_integer(decision.get("receive_handle"), 1, (1 << 63) - 1), file, "Invalid full-width receive handle")
        previous = actor
    if executed:
        _require(all(index < len(decisions) for index in constraints), file, "Complete trial did not execute every replay constraint")
        _require(trial.get("restart_at") == placement, file, "Trial fault placement differs from the manifest")
        _require(type(trial.get("restarts")) is int and trial["restarts"] == campaign.max_restarts,
                 file, "Executed restart count differs from the campaign")
        faults = trial.get("fault_decisions", [] if legacy else None)
        if legacy:
            _require(report.get("restart_kind") == "modeled_fixture" and not faults, file, "Legacy model claims a physical restart")
            return (validator or violations)(trial), runner
        _require(isinstance(faults, list) and len(faults) == trial["restarts"], file, "Fault action count differs from execution")
        for fault in faults:
            _require(fault.get("action") == "restart" and fault.get("placement_grant") == placement
                     and fault.get("preemption_cost") == 0 and fault.get("signal") == 9,
                     file, "Fault action differs from the searched placement")
            _require(_integer(fault.get("terminated_pid"), 1) and _integer(fault.get("replacement_pid"), 1)
                     and fault["terminated_pid"] != fault["replacement_pid"]
                     and fault.get("replacement_incarnation") == fault.get("retired_incarnation", -1) + 1,
                     file, "Restart lacks distinct process/incarnation identities")
    try:
        issues = (validator or violations)(trial)
    except (ValueError, KeyError, TypeError, IndexError):
        raise EvidenceError(file, "Trial contract observations are incomplete or inconsistent") from None
    return issues, runner


def _campaign(files, scenario, variant, platform, *, artifact_prefix=None, report_name="report.json", project_profile=True,
              allow_incomplete=False, elapsed_seconds=None, validator=None, expected_checker=None):
    artifact_prefix = f"{scenario}-{variant}/" if artifact_prefix is None else artifact_prefix
    name = artifact_prefix + report_name
    report = files.json(name)
    _require(report.get("scenario") == scenario and report.get("variant") == variant and report.get("platform") == platform,
             name, "Campaign identity differs from the acceptance bundle")
    _require(report.get("checker_sha256") == (expected_checker or checker_fingerprint()), name, "Contract checker differs from the current implementation")
    campaign = Campaign(**report["bounds"])
    _require(campaign.scenario == scenario and campaign.variant == variant, name, "Campaign bounds have a different identity")
    _require(report.get("completion_policy") == "continue_enabled_else_lowest_v1", name, "Unsupported completion policy")
    legacy = platform == "host-threaded"
    if not legacy:
        _require(isinstance(report.get("source_manifest"), dict) and report["source_manifest"], name, "Missing source provenance")
    placements = [None] if legacy else list(campaign.fault_placements)
    _require(isinstance(report.get("fault_placement_domain"), list)
             and (legacy or all(_integer(p, 0, 2) for p in report["fault_placement_domain"]))
             and _same(report["fault_placement_domain"], placements) and report.get("fault_search") is (not legacy),
             name, "Declared fault domain differs from the campaign")
    _require(report.get("trial_journal") == "trials.jsonl", name, "Unsupported journal reference")
    if platform == "qnx":
        _require(report.get("target", {}).get("system") == "QNX"
                 and report["target"].get("release", "").startswith("8.")
                 and report.get("control_transport") == "qnx-msgsend", name, "Missing QNX 8 target identity")
    levels, frontier = [], {()}
    current = (0, placements[0])
    count = 0
    fingerprint = first_passing = failure = incomplete = None
    reductions = []
    def scope_for(bound, placement):
        if not levels or levels[-1]["preemption_bound"] != bound:
            levels.append({"preemption_bound": bound, "status": "complete", "trials": 0, "valid_orders": 0, "placements": []})
        level = levels[-1]
        if not level["placements"] or level["placements"][-1]["restart_at"] != placement:
            level["placements"].append({"restart_at": placement, "trials": 0, "valid_orders": 0, "status": "complete"})
        return level, level["placements"][-1]
    journal = artifact_prefix + "trials.jsonl"
    for event in files.journal(journal):
        if event.get("phase") != "search":
            _require(failure is not None and event.get("phase") in {"reduce_constraint", "reduce_fault"}, journal, "Unexpected journal phase")
            reductions.append(event)
            continue
        _require(failure is None and incomplete is None and not reductions, journal, "Search continues after its reported termination")
        bound, placement = event["bound"], event["restart_at"]
        _require(_integer(bound, 0, campaign.max_preemptions) and (legacy or _integer(placement, 0, 2)) and placement in placements,
                 journal, "Search exceeds its declared domain")
        if (bound, placement) != current:
            _require(not frontier, journal, "A search scope was left with unexplored checkpoint prefixes")
            k, p = current
            expected = (k, placements[placements.index(p) + 1]) if p != placements[-1] else (k + 1, placements[0])
            _require((bound, placement) == expected, journal, "Search skipped a bound or fault placement")
            current, frontier = expected, {()}
        level, scope = scope_for(bound, placement)
        constraints = _constraints(event["constraints"], journal, campaign.max_grants, 3 if scenario == "gateway" else 2)
        _require(sorted(constraints) == list(range(len(constraints))), journal, "Search manifest is not a contiguous prefix")
        prefix = tuple(constraints[i] for i in range(len(constraints)))
        _require(prefix in frontier, journal, "Search prefix is duplicated or was never reachable")
        frontier.remove(prefix)
        issues, fingerprint = _trial(event["trial"], report, campaign, bound, constraints, placement, journal, fingerprint, validator=validator)
        count += 1
        _require(event.get("trial_number") == count, journal, "Search trial numbering has a gap")
        level["trials"] += 1; scope["trials"] += 1
        if event["trial"]["status"] != "complete":
            _require(allow_incomplete and report.get("status") == "inconclusive", journal, "Search contains an inconclusive trial")
            incomplete = event["trial"]
            level["status"] = scope["status"] = incomplete["status"]
            continue
        level["valid_orders"] += 1; scope["valid_orders"] += 1
        if issues:
            _require(not project_profile or variant == "faulty", journal, "A repaired search contains a contract violation")
            level["status"] = scope["status"] = "failure_found"
            failure = {"trial_number": count, "bound": bound, "restart_at": placement, "violations": issues,
                       "trial": event["trial"], "constraints": {str(i): d["actor"] for i, d in enumerate(event["trial"]["decisions"])}}
        else:
            if first_passing is None:
                first_passing = event["trial"]
            path = tuple(d["actor"] for d in event["trial"]["decisions"])
            for i in range(len(prefix), len(path)):
                for actor in event["trial"]["decisions"][i]["choices"]:
                    if actor != path[i]:
                        frontier.add(path[:i] + (actor,))
    _require(0 < count <= campaign.max_trials and type(report.get("total_trials")) is int and report["total_trials"] == count,
             name, "Trial total is unsupported by the journal or exceeds the budget")
    if allow_incomplete and report.get("status") == "inconclusive":
        _require(failure is None and not reductions and report.get("failure") is None
                 and _same(report.get("inconclusive_trial"), incomplete), name, "Inconclusive outcome contradicts its journal")
        if incomplete is None:
            _require(count == campaign.max_trials or
                     (type(elapsed_seconds) in (int, float) and math.isfinite(elapsed_seconds) and elapsed_seconds >= campaign.max_seconds),
                     name, "No recorded trial or time budget explains termination")
            if not frontier:
                k, p = current
                current = (k, placements[placements.index(p) + 1]) if p != placements[-1] else (k + 1, placements[0])
                _require(current[0] <= campaign.max_preemptions, name, "A fully exhausted search was mislabeled inconclusive")
            level, scope = scope_for(*current)
            level["status"] = scope["status"] = "budget_exhausted"
    _require(_same(report.get("levels"), levels), name, "Coverage levels differ from reconstructed search evidence")
    _require(_same(report.get("sample_passing_trial"), first_passing), name, "Passing example is not the recorded complete search trial")
    if report.get("status") == "clean_within_bounds":
        _require(not project_profile or variant == "fixed", name, "Expected faulty acceptance case contains no counterexample")
        _require(failure is None and not frontier and current == (campaign.max_preemptions, placements[-1])
                 and report.get("status") == "clean_within_bounds" and report.get("failure") is None,
                 name, "Repaired search does not exhaust every declared bound and fault placement")
        _require(not reductions, journal, "Clean campaign has reduction events")
    elif report.get("status") != "inconclusive" or not allow_incomplete:
        _require(failure is not None and report.get("status") == "failure" and _same(report.get("failure"), failure),
                 name, "Counterexample differs from retained search observations")
        _require(report.get("search_necessity_gate") is (failure["bound"] > 0)
                 and (not project_profile or failure["bound"] in {1, 2}),
                 name, "Zero-preemption search necessity is not established")
        _reduction(report, campaign, reductions, journal, fingerprint, validator=validator)
        _replay(files, report, fingerprint, prefix=artifact_prefix, require_replay=project_profile, validator=validator)
    return {"case": f"{scenario}-{variant}", "search_trials": count, "reduction_trials": len(reductions),
            "complete_bounds": [l["preemption_bound"] for l in levels if l["status"] == "complete"],
            "runner_sha256": fingerprint, "bounds": report["bounds"], "target": report.get("target"),
            "completion_policy": report["completion_policy"], "fault_placement_domain": placements,
            "subject_status": report["status"]}


def _reduction(report, campaign, events, file, fingerprint, *, validator=None):
    failure, reduction = report["failure"], report["reduction"]
    actors = 3 if campaign.scenario == "gateway" else 2
    constraints = _constraints(failure["constraints"], file, campaign.max_grants, actors)
    retained, placement, wanted = failure["trial"], failure["restart_at"], failure["violations"][0]["rule"]
    original = {"executed_grants": len(retained["decisions"]), "constraints": len(constraints), "restarts": retained["restarts"]}
    fault_count = 0
    for event in events:
        candidate = _constraints(event["constraints"], file, campaign.max_grants, actors)
        current_campaign = campaign
        if event["phase"] == "reduce_constraint":
            removed = event.get("removed_index")
            _require(removed in constraints and candidate == {i: a for i, a in constraints.items() if i != removed},
                     file, "Reduction candidate does not remove exactly its declared constraint")
            _require(event["restart_at"] == placement, file, "Constraint reduction changed fault placement")
        else:
            fault_count += 1
            _require(candidate == constraints and event.get("max_restarts") == 0 and event["restart_at"] == 0,
                     file, "Invalid fault-removal candidate")
            current_campaign = Campaign(**{**campaign.__dict__, "max_restarts": 0, "restart_placements": None})
        _require(event["bound"] == failure["bound"], file, "Reduction changed the preemption bound")
        issues, _ = _trial(event["trial"], report, current_campaign, failure["bound"], candidate,
                           event["restart_at"], file, fingerprint, validator=validator)
        accepted = event["trial"]["status"] == "complete" and wanted in {v["rule"] for v in issues}
        _require(type(event.get("accepted")) is bool and event["accepted"] == accepted,
                 file, "Reduction acceptance differs from the observed predicate")
        if accepted:
            constraints, retained, placement, campaign = candidate, event["trial"], event["restart_at"], current_campaign
    after = {"executed_grants": len(retained["decisions"]), "constraints": len(constraints), "restarts": retained["restarts"]}
    expected = {"before": original, "after": after, "constraints": {str(i): a for i, a in constraints.items()},
                "trial": retained, "campaign": campaign.__dict__, "restart_at": placement, "failure_rule": wanted,
                "candidates_rechecked": len(events), "fault_candidates_rechecked": fault_count,
                "status": "reduced" if after["constraints"] < original["constraints"] or after["restarts"] < original["restarts"] else "no_verified_reduction"}
    for field, value in expected.items():
        # Campaign JSON represents restart-placement tuples as lists.
        _require(json.dumps(reduction.get(field), sort_keys=True) == json.dumps(value, sort_keys=True),
                 file, f"Reduction {field} differs from its rechecked evidence")


def _replay(files, report, fingerprint, *, prefix, require_replay=True, validator=None):
    witness = files.json(prefix + "witness.json")
    reduction = report["reduction"]
    campaign = Campaign(**reduction["campaign"])
    expected = {"platform": report["platform"], "campaign": reduction["campaign"], "bound": report["failure"]["bound"],
                "constraints": reduction["constraints"], "failure_rule": reduction["failure_rule"],
                "completion_policy": report["completion_policy"], "runner_sha256": fingerprint,
                "checker_sha256": report["checker_sha256"], "source_manifest": report.get("source_manifest"),
                "restart_at": reduction["restart_at"]}
    for field, value in expected.items():
        _require(_same(witness.get(field), value), prefix + "witness.json", f"Witness {field} differs from discovered/reduced evidence")
    if not require_replay and not (files.root / (prefix + "replay.json")).exists():
        return
    replay = files.json(prefix + "replay.json")
    for field, source in [("platform", "platform"), ("bounds", "campaign"), ("bound", "bound"),
                          ("constraints", "constraints"), ("failure_rule", "failure_rule"), ("completion_policy", "completion_policy"),
                          ("runner_sha256", "runner_sha256"), ("source_manifest", "source_manifest"), ("restart_at", "restart_at")]:
        _require(_same(replay.get(field), expected[source]), prefix + "replay.json", f"Replay {field} differs from its witness")
    name = prefix + "replay.json"
    attempts = replay["trials"]
    _require(isinstance(attempts, list) and attempts and _integer(replay.get("requested_runs"), 1, 10000)
             and len(attempts) == replay["requested_runs"], name, "Requested attempts are not all retained")
    counts = Counter()
    constraints = _constraints(witness["constraints"], name, campaign.max_grants, 3 if campaign.scenario == "gateway" else 2)
    for index, attempt in enumerate(attempts, 1):
        _require(attempt.get("attempt") == index, name, "Replay attempt numbering has a gap")
        trial = attempt["trial"]
        observed, _ = _trial(trial, report, campaign, witness["bound"], constraints, witness.get("restart_at"), name, fingerprint, validator=validator)
        complete = trial["status"] == "complete"
        same = complete and witness["failure_rule"] in {v["rule"] for v in observed}
        _require(type(attempt.get("reproduced")) is bool and attempt["reproduced"] == same
                 and attempt.get("violations") == observed, name, "Replay predicate differs from retained observations")
        counts["completed_runs"] += complete
        counts["reproduced_runs"] += same
        counts["nonreproducing_runs"] += complete and not same
        counts["inconclusive_runs"] += not complete
    counts["attempted_runs"] = len(attempts)
    for field in ("attempted_runs", "completed_runs", "reproduced_runs", "nonreproducing_runs", "inconclusive_runs"):
        _require(type(replay.get(field)) is int and replay[field] == counts[field], name, f"Replay {field} differs from retained attempts")
    all_same = counts["reproduced_runs"] == replay["requested_runs"]
    status = "reproduced" if all_same else "partial_reproduction" if counts["reproduced_runs"] else "not_reproduced"
    _require(replay.get("reproduced") is all_same and replay.get("status") == status
             and replay.get("reproduction_rate") == f"{counts['reproduced_runs']}/{len(attempts)}", name, "Replay summary contradicts its denominator")
    _require(not require_replay or all_same, name, "Acceptance requires every requested replay to reproduce its predicate")


def audit_report(path: Path) -> dict:
    path = Path(path)
    files = _Files(path.parent)
    issues, cases = [], []
    platform = None
    try:
        report = files.json(path.name)
        platform = report.get("platform")
        _require(platform in {"qnx", "posix-process", "host-threaded"}, path.name, "Unsupported execution platform")
        _require(report.get("status") in {"failure", "clean_within_bounds"}, path.name,
                 "Campaign is inconclusive; no complete contract outcome is established")
        cases.append(_campaign(files, report["scenario"], report["variant"], platform,
                               artifact_prefix="", report_name=path.name, project_profile=False))
    except (EvidenceError, ValueError, KeyError, TypeError, IndexError, OSError) as error:
        issues.append({"file": getattr(error, "file", path.name), "message": getattr(error, "message", "Malformed or missing campaign evidence")})
    return {"schema_version": 1, "mode": "campaign", "status": "consistent" if not issues else "inconsistent_or_incomplete",
            "passed": not issues, "platform": platform, "issues": issues, "cases": cases, "artifacts_sha256": files.hashes,
            "scope": "Evidence consistency for one completed campaign; a consistent failure remains an application violation. Legacy threaded models do not establish process restart or QNX execution."}


def _benchmark(files, platform):
    name = "throughput/benchmark.json"
    result = files.json(name)
    report = files.json("registry-fixed/report.json")
    campaign = Campaign(**result["configuration"]["campaign"])
    trials = result["trials"]
    _require(result.get("platform") == platform and result.get("scenario") == "registry"
             and campaign.scenario == "registry" and campaign.variant == "fixed" and campaign.max_preemptions == 0,
             name, "Timing configuration differs from the declared fixed registry baseline")
    _require(result["configuration"].get("runner_sha256") == report["sample_passing_trial"]["runner_sha256"]
             and result["configuration"].get("target") == report.get("target")
             and result["configuration"].get("control_transport") == report.get("control_transport"),
             name, "Timing provenance differs from the repaired registry build")
    _require(_integer(result.get("runs"), 1, 10000) and _integer(result.get("warmup_runs"), 0, 1000)
             and isinstance(trials, list) and len(trials) == result["runs"], name, "Timing sample count is unsupported")
    for trial in trials:
        observed, _ = _trial(trial, report, campaign, 0, {}, 0, name, result["configuration"]["runner_sha256"])
        _require(trial["status"] == "complete" and not observed, name, "Timing baseline contains an incomplete or failing trial")
    durations = sorted(t["duration_seconds"] for t in trials)
    elapsed = result.get("elapsed_seconds")
    _require(type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed > 0 and elapsed + 1e-9 >= sum(durations),
             name, "Invalid end-to-end timing denominator")
    expected = {"p50_seconds": durations[math.ceil(len(trials) * .5) - 1],
                "p95_seconds": durations[math.ceil(len(trials) * .95) - 1],
                "completed_trials_per_minute": len(trials) * 60 / elapsed}
    for field, value in expected.items():
        recorded = result.get(field)
        _require(type(recorded) in (int, float) and math.isfinite(recorded)
                 and math.isclose(recorded, value, rel_tol=1e-9, abs_tol=1e-12), name, f"Timing {field} differs from retained samples")
    _require(result.get("quantile_method") == "nearest_rank" and result.get("inconclusive_runs") == 0
             and result.get("timeout_rate") == 0 and result.get("unclassified_errors") == 0,
             name, "Timing completion/error summary is inconsistent")
    return {"scenario": "registry", "runs": len(trials), "p50_seconds": expected["p50_seconds"],
            "p95_seconds": expected["p95_seconds"], "warmup_count_scope": "Declared; warm-up observations are not retained"}


def audit_acceptance(root: Path) -> dict:
    files = _Files(root)
    issues, cases = [], []
    platform = benchmark = None
    try:
        acceptance = files.json("acceptance.json")
        platform = acceptance.get("platform")
        _require(platform in {"qnx", "posix-process"}, "acceptance.json", "Unsupported execution platform")
        required = {"control_probes", "throughput", "gateway_faulty", "gateway_faulty_replay", "gateway_fixed",
                    "registry_faulty", "registry_faulty_replay", "registry_fixed"}
        checks = acceptance.get("checks", {})
        _require(isinstance(checks, dict) and required <= checks.keys() and all(v is True for v in checks.values())
                 and acceptance.get("passed") is True, "acceptance.json", "Acceptance is incomplete; inspect its campaign reports")
        probes = files.json("probes.json", versioned=False)
        control = probes.get("interleave-control-probe", {})
        for flag in ("stale_grant_rejected", "channel_abort_releases_sender", "coordinator_death_releases_sender"):
            _require(control.get(flag) is True, "probes.json", f"Control probe did not establish {flag}")
        _require(control.get("timeout", {}).get("sender_timeout_observed") is True
                 and control["timeout"].get("late_reply_rejected") is True, "probes.json", "Control timeout/late reply evidence is missing")
        for probe in probes.values():
            _require(isinstance(probe, dict) and probe.get("platform") == platform and probe.get("passed") is True,
                     "probes.json", "Probe platform or result differs from acceptance")
        if platform == "qnx":
            _require(control.get("receive_handle_bytes") == 8 and probes.get("interleave-checkpoint-probe", {}).get("grants") == 4,
                     "probes.json", "Missing native checkpoint/full-width receive-ID evidence")
    except (EvidenceError, ValueError, KeyError, TypeError, IndexError, OSError) as error:
        issues.append({"file": getattr(error, "file", "acceptance.json"),
                       "message": getattr(error, "message", "Malformed or missing acceptance evidence")})
    if platform in {"qnx", "posix-process"}:
        for scenario in ("gateway", "registry"):
            for variant in ("faulty", "fixed"):
                try:
                    cases.append(_campaign(files, scenario, variant, platform))
                except (EvidenceError, ValueError, KeyError, TypeError, IndexError, OSError) as error:
                    issues.append({"file": getattr(error, "file", f"{scenario}-{variant}/report.json"),
                                   "message": getattr(error, "message", "Malformed or missing campaign evidence")})
        for scenario in ("gateway", "registry"):
            pair = [c for c in cases if c["case"].startswith(scenario + "-")]
            if len(pair) == 2:
                before, after = pair
                fields = ("completion_policy", "fault_placement_domain", "target")
                if ({k: v for k, v in before["bounds"].items() if k != "variant"}
                        != {k: v for k, v in after["bounds"].items() if k != "variant"}
                        or any(before[field] != after[field] for field in fields)):
                    issues.append({"file": scenario + "-fixed/report.json", "message": "Repair comparison has mismatched bounds, target or policy"})
        try:
            benchmark = _benchmark(files, platform)
        except (EvidenceError, ValueError, KeyError, TypeError, IndexError, OSError) as error:
            issues.append({"file": getattr(error, "file", "throughput/benchmark.json"),
                           "message": getattr(error, "message", "Malformed or missing timing evidence")})
    return {"schema_version": 1, "status": "consistent" if not issues else "inconsistent_or_incomplete",
            "passed": not issues, "platform": platform, "issues": issues, "cases": cases, "benchmark": benchmark,
            "artifacts_sha256": files.hashes,
            "scope": "Internal consistency, declared checkpoint coverage and retained outcomes; not execution attestation or arbitrary schedule coverage"}
