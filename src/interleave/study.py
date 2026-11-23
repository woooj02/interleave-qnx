"""Matched controlled-scheduler experiments with retained, audited observations."""
from dataclasses import replace
from itertools import permutations
import json
import math
from pathlib import Path
import time

from .engine import Campaign, checker_fingerprint, evaluate, explore, make_witness, reduce_failure
from .evidence import _Files, _campaign, _integer, _require, _same, _trial
from .report import write_report
from .sampling import MASK, POLICY, placement_index, trial_seed

METHODS = ("normal", "random", "bounded")
ORDERS = tuple(permutations(METHODS))


def _configuration(campaign, repeats, budget, seed, warmup):
    if (not _integer(repeats, 1, 120) or not _integer(budget, 1, 10000)
            or not _integer(seed, 0, MASK) or not _integer(warmup, 0, 100)):
        raise ValueError("Invalid study repeats, trial budget, uint64 seed, or warm-up count")
    return {"campaign": replace(campaign, max_trials=budget).__dict__, "repeats": repeats,
            "trial_budget_per_method": budget, "seed": seed, "warmup_runs": warmup,
            "method_order": [list(ORDERS[i % len(ORDERS)]) for i in range(repeats)]}


def _write(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def _identity(backend, campaign):
    fingerprint = backend.fingerprint(campaign)
    metadata = backend.metadata[("coid:" if campaign.scenario == "coid" else "") + campaign.variant]
    return {"schema_version": 1, "platform": backend.platform, "scenario": campaign.scenario,
            "variant": campaign.variant, "completion_policy": backend.completion_policy,
            "source_manifest": metadata["source_manifest"], "runner_sha256": fingerprint,
            "target": {key: metadata[key] for key in ("system", "release", "architecture", "compiler")},
            "control_transport": metadata["control_transport"], "restart_kind": "process"}


def _sample(campaign, backend, method, repetition, seed, directory, placements):
    started = time.perf_counter()
    with (directory / "trials.jsonl").open("w") as stream:
        for index in range(campaign.max_trials):
            if index and time.perf_counter() - started >= campaign.max_seconds:
                break
            extra = {}
            placement = placements[index % len(placements)]
            if method == "random":
                sampled = trial_seed(seed, repetition, index)
                placement = placements[placement_index(sampled, len(placements))]
                extra["sampling_seed"] = sampled
            trial = backend.run(campaign, campaign.max_preemptions, {}, restart_at=placement, **extra)
            issues = evaluate(trial)
            event = {"phase": "sample", "trial_number": index + 1, "bound": campaign.max_preemptions,
                     "restart_at": placement, "constraints": {}, "trial": trial, **extra}
            stream.write(json.dumps(event) + "\n"); stream.flush()
            if trial["status"] != "complete" or issues:
                break
    return time.perf_counter() - started


def _bounded(campaign, backend, directory):
    started = time.perf_counter()
    with (directory / "trials.jsonl").open("w") as stream:
        def record(event):
            stream.write(json.dumps(event) + "\n"); stream.flush()
        result = explore(campaign, backend, record)
        elapsed = time.perf_counter() - started
        # Diagnostic reduction is retained but excluded from discovery latency.
        diagnostic_started = time.perf_counter()
        if result["failure"]:
            result["reduction"] = reduce_failure(campaign, backend, result["failure"], record)
            _write(directory / "witness.json", make_witness(result))
    result["trial_journal"] = "trials.jsonl"
    write_report(directory, result)
    return elapsed, time.perf_counter() - diagnostic_started


def _observed(files, prefix, identity, campaign, method, repetition, seed):
    """Recount each discovery trial and verify the actual decision policy."""
    placements = list(campaign.fault_placements)
    count = completed = 0
    hit = rule = incomplete = None
    durations = 0.0
    orders = set()
    name = prefix + "trials.jsonl"
    for event in files.journal(name):
        if method == "bounded" and event.get("phase") in {"reduce_constraint", "reduce_fault"}:
            continue  # Rechecked by the complete/partial frontier audit below.
        _require(hit is None and incomplete is None, name, "Trials continue after discovery termination")
        count += 1
        _require(event.get("trial_number") == count and count <= campaign.max_trials,
                 name, "Discovery trial count exceeds its matched budget")
        trial = event["trial"]
        constraints = {int(i): actor for i, actor in event["constraints"].items()}
        expected_identity = identity
        if method != "bounded":
            _require(event.get("phase") == "sample" and event.get("bound") == campaign.max_preemptions
                     and event.get("constraints") == {}, name, "Invalid sampling manifest")
            placement = placements[(count - 1) % len(placements)]
            if method == "random":
                sampled = trial_seed(seed, repetition, count - 1)
                placement = placements[placement_index(sampled, len(placements))]
                _require(type(event.get("sampling_seed")) is int and event["sampling_seed"] == sampled
                         and type(trial.get("sampling_seed")) is int and trial["sampling_seed"] == sampled,
                         name, "Random stream differs from the declared seed/repetition")
                expected_identity = {**identity, "completion_policy": POLICY}
            else:
                _require("sampling_seed" not in event and "sampling_seed" not in trial, name, "Normal control uses a random stream")
            _require(event.get("restart_at") == placement, name, "Sampling restart choice differs from the declared policy")
        issues, _ = _trial(trial, expected_identity, campaign, event["bound"], constraints,
                           event["restart_at"], name, identity["runner_sha256"])
        durations += trial["duration_seconds"]
        if trial["status"] == "complete":
            completed += 1
            orders.add(json.dumps([event["restart_at"], [(d["actor"], d.get("incarnation"), d["checkpoint"])
                                                       for d in trial["decisions"]]], separators=(",", ":")))
            if issues:
                hit, rule = count, issues[0]["rule"]
        else:
            incomplete = trial["status"]
    _require(count > 0, name, "No discovery executions retained")
    return {"total_trials": count, "completed_trials": completed, "inconclusive_trials": count - completed,
            "first_failure_trial": hit, "failure_rule": rule, "unique_completed_orders": len(orders),
            "repeated_completed_orders": completed - len(orders)}, durations, incomplete


def _block(files, prefix, identity, campaign, method, repetition, seed, elapsed, postprocess):
    observed, durations, incomplete = _observed(files, prefix, identity, campaign, method, repetition, seed)
    _require(type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed > 0
             and elapsed + 1e-9 >= durations, prefix + "block.json", "Invalid discovery-time denominator")
    _require(type(postprocess) in (int, float) and math.isfinite(postprocess) and postprocess >= 0,
             prefix + "block.json", "Invalid diagnostic-time denominator")
    completed_bounds = []
    if method == "bounded":
        report = files.json(prefix + "report.json")
        _require(_same(report.get("bounds"), campaign.__dict__), prefix + "report.json", "Bounded campaign changes the matched configuration")
        for key in ("platform", "scenario", "variant", "completion_policy", "source_manifest", "target", "control_transport", "restart_kind"):
            _require(_same(report.get(key), identity[key]), prefix + "report.json", "Method target/provenance differs: " + key)
        checked = _campaign(files, campaign.scenario, campaign.variant, identity["platform"], artifact_prefix=prefix,
                            project_profile=False, allow_incomplete=True, elapsed_seconds=elapsed)
        _require(checked["runner_sha256"] == identity["runner_sha256"], prefix + "report.json", "Method runner differs")
        status = checked["subject_status"]
        completed_bounds = checked["complete_bounds"]
    elif incomplete:
        status = "inconclusive"
    elif observed["first_failure_trial"] is not None:
        status = "failure"
    else:
        _require(observed["total_trials"] == campaign.max_trials or elapsed >= campaign.max_seconds,
                 prefix + "block.json", "Sample has neither a counterexample nor an exhausted declared budget")
        status = "sampled_without_violation"
    if status == "inconclusive":
        termination = "inconclusive_trial" if incomplete else "trial_budget" if observed["total_trials"] == campaign.max_trials else "time_budget"
    else:
        termination = "violation" if status == "failure" else "bounded_complete" if status == "clean_within_bounds" else (
            "trial_budget" if observed["total_trials"] == campaign.max_trials else "time_budget")
    return {"method": method, "repetition": repetition, "status": status, "termination": termination,
            **observed, "completed_bounds": completed_bounds, "elapsed_seconds": elapsed,
            "diagnostic_seconds_excluded": postprocess}


def _median(values):
    return sorted(values)[math.ceil(len(values) * .5) - 1] if values else None


def _aggregate(blocks, repeats):
    result = {}
    for method in METHODS:
        selected = [block for block in blocks if block["method"] == method]
        hits = [b["first_failure_trial"] for b in selected if b["first_failure_trial"] is not None]
        result[method] = {"discoveries": len(hits), "repetitions": repeats, "discovery_rate": f"{len(hits)}/{repeats}",
            "first_failure_trials_p50_when_found": _median(hits), "first_failure_trials_all": [b["first_failure_trial"] for b in selected],
            "no_discovery_runs": repeats - len(hits), "bounded_clean_runs": sum(b["status"] == "clean_within_bounds" for b in selected),
            "sampled_without_violation_runs": sum(b["status"] == "sampled_without_violation" for b in selected),
            "execution_inconclusive_runs": sum(b["inconclusive_trials"] > 0 for b in selected),
            "elapsed_p50_seconds_all_runs": _median([b["elapsed_seconds"] for b in selected]),
            "discovery_trials_total": sum(b["total_trials"] for b in selected),
            "unique_completed_orders_per_run": [b["unique_completed_orders"] for b in selected]}
    return result


def compare_schedulers(campaign, backend, output, *, repeats=24, budget=64, seed=0, warmup=3):
    configuration = _configuration(campaign, repeats, budget, seed, warmup)
    campaign = Campaign(**configuration["campaign"])
    if backend.platform not in {"posix-process", "qnx"} or not getattr(backend, "supports_fault_search", False):
        raise ValueError("Scheduler comparisons require the real process backend")
    identity = _identity(backend, campaign)
    if backend.metadata[("coid:" if campaign.scenario == "coid" else "") + campaign.variant].get("sampling_policy") != POLICY:
        raise ValueError("Rebuild and deploy a runner supporting seeded eligible-actor sampling")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    files = _Files(output)
    placements = backend.fault_choices(campaign)
    with (output / "warmup.jsonl").open("w") as stream:
        for index in range(warmup):
            placement = placements[index % len(placements)]
            trial = backend.run(campaign, 0, {}, restart_at=placement)
            evaluate(trial)
            stream.write(json.dumps({"bound": 0, "restart_at": placement, "trial": trial}) + "\n")
            if trial["status"] != "complete":
                raise ValueError("Warm-up execution is inconclusive; inspect retained observations")
    blocks = []
    for repetition, order in enumerate(configuration["method_order"]):
        for method in order:
            prefix = f"repeat-{repetition:03d}/{method}/"
            directory = output / prefix
            directory.mkdir(parents=True)
            if method == "bounded":
                elapsed, diagnostic = _bounded(campaign, backend, directory)
            else:
                elapsed = _sample(campaign, backend, method, repetition, seed, directory, placements)
                diagnostic = 0.0
            block = _block(files, prefix, identity, campaign, method, repetition, seed, elapsed, diagnostic)
            _write(directory / "block.json", block)
            blocks.append(block)
    report = {"schema_version": 1, "kind": "scheduler-comparison", "identity": identity, "configuration": configuration,
        "checker_sha256": checker_fingerprint(), "blocks": blocks, "summary": _aggregate(blocks, repeats),
        "scope": "Same instrumented application, runner, oracle, maximum preemption bound, restart domain and discovery budget. Normal rotates fault placements; random samples eligible actors under the same bound, not uniformly complete schedules. Bounded search iterates k=0 upward. First failure or budget stops discovery. Reduction is excluded from discovery latency. Conditional first-hit medians exclude no-discovery runs. Results do not compare with uncontrolled OS stress testing or generalize beyond this workload."}
    _write(output / "report.json", report)
    audit = audit_study(output / "report.json")
    _write(output / "audit.json", audit)
    if not audit["passed"]:
        raise ValueError("Scheduler comparison failed its retained-evidence audit")
    from .report import write_scheduler_report
    write_scheduler_report(output, report)
    return report


def audit_study(path):
    path = Path(path)
    files = _Files(path.parent)
    try:
        report = files.json(path.name)
        _require(report.get("kind") == "scheduler-comparison" and report.get("checker_sha256") == checker_fingerprint(),
                 path.name, "Unsupported comparison or different contract checker")
        config = report["configuration"]
        campaign = Campaign(**config["campaign"])
        expected = _configuration(campaign, config["repeats"], config["trial_budget_per_method"], config["seed"], config["warmup_runs"])
        _require(_same(config, expected), path.name, "Matched configuration or balanced method order changed")
        identity = report["identity"]
        _require(identity.get("platform") in {"qnx", "posix-process"} and identity.get("scenario") == campaign.scenario
                 and identity.get("variant") == campaign.variant and identity.get("completion_policy") == "continue_enabled_else_lowest_v1",
                 path.name, "Unsupported execution identity")
        if identity["platform"] == "qnx":
            _require(identity.get("target", {}).get("system") == "QNX" and identity["target"].get("release", "").startswith("8.")
                     and identity.get("control_transport") == "qnx-msgsend", path.name, "Missing QNX 8 identity")
        warmups = 0
        placements = list(campaign.fault_placements)
        for event in files.journal("warmup.jsonl"):
            placement = placements[warmups % len(placements)]
            _require(event.get("bound") == 0 and event.get("restart_at") == placement, "warmup.jsonl", "Warm-up policy differs")
            _trial(event["trial"], identity, campaign, 0, {}, placement, "warmup.jsonl", identity["runner_sha256"])
            _require(event["trial"]["status"] == "complete", "warmup.jsonl", "Inconclusive warm-up")
            warmups += 1
        _require(warmups == config["warmup_runs"], "warmup.jsonl", "Warm-up count changed")
        blocks = []
        for repetition, order in enumerate(config["method_order"]):
            for method in order:
                prefix = f"repeat-{repetition:03d}/{method}/"
                block = files.json(prefix + "block.json", versioned=False)
                expected_block = _block(files, prefix, identity, campaign, method, repetition, config["seed"],
                                        block["elapsed_seconds"], block["diagnostic_seconds_excluded"])
                _require(_same(block, expected_block), prefix + "block.json", "Method summary contradicts retained observations")
                blocks.append(expected_block)
        _require(_same(report.get("blocks"), blocks) and _same(report.get("summary"), _aggregate(blocks, config["repeats"])),
                 path.name, "Comparison summary or censored denominators differ from observations")
        return {"schema_version": 1, "passed": True, "status": "consistent", "platform": identity["platform"],
                "discovery_trials": sum(b["total_trials"] for b in blocks), "method_runs": len(blocks),
                "issues": [], "artifacts_sha256": files.hashes,
                "scope": "Retained policy, provenance, bounded coverage, outcome and denominator consistency; not trusted execution attestation or a general performance claim"}
    except (ValueError, KeyError, TypeError, IndexError, OSError) as error:
        return {"schema_version": 1, "passed": False, "status": "inconsistent_or_incomplete",
                "issues": [{"file": getattr(error, "file", path.name), "message": getattr(error, "message", "Malformed or missing comparison evidence")}],
                "artifacts_sha256": files.hashes}
