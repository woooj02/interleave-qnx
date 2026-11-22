"""Stateless prefix exploration of real compiled scenario executions."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import subprocess
import time

from .contracts import violations


@dataclass(frozen=True)
class Campaign:
    scenario: str
    variant: str
    max_preemptions: int = 2
    max_grants: int = 32
    max_trials: int = 500
    max_seconds: float = 300
    trial_timeout: float = 10

    def __post_init__(self):
        if self.scenario not in {"gateway", "registry"} or self.variant not in {"faulty", "fixed"}:
            raise ValueError("Unsupported scenario or variant")
        limits = [(self.max_preemptions, 0, 2), (self.max_grants, 1, 1000),
                  (self.max_trials, 1, 100000)]
        if any(type(x) is not int or not lo <= x <= hi for x, lo, hi in limits):
            raise ValueError("Invalid integer search limit")
        if any(type(x) not in {int, float} or not 0 < x <= 86400
               for x in [self.max_seconds, self.trial_timeout]):
            raise ValueError("Invalid time limit")

    @classmethod
    def from_dict(cls, value: dict) -> "Campaign":
        if not isinstance(value, dict):
            raise ValueError("Campaign must be an object")
        if value.get("schema_version") != 1:
            raise ValueError("Expected schema_version: 1")
        allowed = {"schema_version", "scenario", "variant", "bounds"}
        if set(value) - allowed:
            raise ValueError("Unknown campaign fields")
        bounds = value.get("bounds", {})
        if not isinstance(bounds, dict) or set(bounds) - {
            "max_preemptions", "max_grants", "max_trials", "max_seconds", "trial_timeout"
        }:
            raise ValueError("Unknown or malformed bounds")
        return cls(scenario=value["scenario"], variant=value["variant"], **bounds)


class LocalBackend:
    platform = "host-threaded"
    completion_policy = "continue_enabled_else_lowest_v1"

    def __init__(self, build_dir: Path):
        self.build_dir = Path(build_dir)

    def binary(self, campaign: Campaign) -> Path:
        variant = "before" if campaign.variant == "faulty" else "after"
        binary = self.build_dir / f"interleave-trial-{variant}"
        if not binary.is_file():
            raise ValueError("Trial binary missing; run the documented CMake build first")
        return binary

    def fingerprint(self, campaign: Campaign) -> str:
        return hashlib.sha256(self.binary(campaign).read_bytes()).hexdigest()

    def run(self, campaign: Campaign, bound: int, constraints: dict[int, int]) -> dict:
        actors = 3 if campaign.scenario == "gateway" else 2
        if type(bound) is not int or not 0 <= bound <= campaign.max_preemptions:
            raise ValueError("Replay bound exceeds the declared campaign")
        if not isinstance(constraints, dict) or any(
            type(i) is not int or not 0 <= i < campaign.max_grants or
            type(actor) is not int or not 0 <= actor < actors
            for i, actor in constraints.items()
        ):
            raise ValueError("Invalid replay constraint")
        binary = self.binary(campaign)
        runner_sha256 = self.fingerprint(campaign)
        encoded = ",".join(f"{i}:{a}" for i, a in sorted(constraints.items()))
        command = [str(binary.resolve()), "--scenario", campaign.scenario,
                   "--bound", str(bound), "--max-grants", str(campaign.max_grants)]
        if encoded:
            command += ["--constraints", encoded]
        start = time.perf_counter()
        try:
            run = subprocess.run(command, capture_output=True, text=True,
                                 timeout=campaign.trial_timeout, check=False)
        except subprocess.TimeoutExpired:
            return {"schema_version": 1, "platform": "host-threaded", "scenario": campaign.scenario,
                    "variant": campaign.variant, "status": "trial_timeout", "decisions": [],
                    "observations": {}, "duration_seconds": time.perf_counter() - start,
                    "runner_sha256": runner_sha256, "completion_policy": self.completion_policy}
        if run.returncode:
            raise ValueError("Compiled trial runner failed; inspect the build or scenario arguments")
        trial = json.loads(run.stdout)
        if (trial.get("schema_version") != 1 or trial.get("scenario") != campaign.scenario
                or trial.get("variant") != campaign.variant or trial.get("platform") != self.platform
                or trial.get("completion_policy") != self.completion_policy):
            raise ValueError("Trial identity mismatch")
        trial["duration_seconds"] = time.perf_counter() - start
        trial["runner_sha256"] = runner_sha256
        return trial


def explore(campaign: Campaign, backend: LocalBackend) -> dict:
    started = time.monotonic()
    report = {"schema_version": 1, "platform": "host-threaded", "scenario": campaign.scenario,
              "variant": campaign.variant, "status": "inconclusive", "total_trials": 0,
              "bounds": campaign.__dict__, "levels": [], "failure": None,
              "completion_policy": backend.completion_policy}
    for bound in range(campaign.max_preemptions + 1):
        stack: list[tuple[int, ...]] = [()]
        level = {"preemption_bound": bound, "status": "running", "trials": 0,
                 "valid_orders": 0}
        report["levels"].append(level)
        while stack:
            if report["total_trials"] >= campaign.max_trials or time.monotonic() - started >= campaign.max_seconds:
                level["status"] = "budget_exhausted"
                return report
            prefix = stack.pop()
            constraints = dict(enumerate(prefix))
            trial = backend.run(campaign, bound, constraints)
            report["total_trials"] += 1
            level["trials"] += 1
            if trial["status"] != "complete":
                level["status"] = trial["status"]
                report["inconclusive_trial"] = trial
                return report
            level["valid_orders"] += 1
            issues = violations(trial)
            if issues:
                level["status"] = "failure_found"
                lower_clean = all(x["status"] == "complete" for x in report["levels"][:-1])
                report["status"] = "failure"
                report["search_necessity_gate"] = lower_clean and bound > 0
                report["failure"] = {"trial_number": report["total_trials"], "bound": bound,
                                     "violations": issues, "trial": trial,
                                     "constraints": {i: d["actor"] for i, d in enumerate(trial["decisions"])}}
                return report
            decisions = trial["decisions"]
            path = tuple(d["actor"] for d in decisions)
            # Branch only beyond the supplied prefix. Earlier alternatives were
            # already queued by its parent; each path is explored once per bound.
            for i in range(len(decisions) - 1, len(prefix) - 1, -1):
                for actor in reversed(decisions[i]["choices"]):
                    if actor != path[i]:
                        stack.append(path[:i] + (actor,))
        level["status"] = "complete"
    report["status"] = "clean_within_bounds"
    return report


def reduce_failure(campaign: Campaign, backend: LocalBackend, failure: dict) -> dict:
    original = {int(i): a for i, a in failure["constraints"].items()}
    current = dict(original)
    retained = failure["trial"]
    wanted = failure["violations"][0]["rule"]
    rechecked = 0
    changed = True
    budget_exhausted = False
    deadline = time.monotonic() + campaign.max_seconds
    while changed and rechecked < campaign.max_trials and time.monotonic() < deadline:
        changed = False
        for index in sorted(current):
            if rechecked >= campaign.max_trials or time.monotonic() >= deadline:
                budget_exhausted = True
                break
            candidate = {i: a for i, a in current.items() if i != index}
            trial = backend.run(campaign, failure["bound"], candidate)
            rechecked += 1
            if trial["status"] == "complete" and wanted in {v["rule"] for v in violations(trial)}:
                current, retained, changed = candidate, trial, True
    if changed and (rechecked >= campaign.max_trials or time.monotonic() >= deadline):
        budget_exhausted = True
    return {"status": "reduced" if len(current) < len(original) else "no_verified_reduction",
            "before": {"executed_grants": len(failure["trial"]["decisions"]),
                       "constraints": len(original), "restarts": failure["trial"]["restarts"]},
            "after": {"executed_grants": len(retained["decisions"]),
                      "constraints": len(current), "restarts": retained["restarts"]},
            "candidates_rechecked": rechecked, "constraints": current, "trial": retained,
            "failure_rule": wanted, "minimality": "budget_limited" if budget_exhausted else "one_constraint_at_a_time"}


def replay_witness(witness: dict, backend: LocalBackend, runs: int = 20) -> dict:
    """Measure the same predicate across fresh executions of one witness."""
    if type(runs) is not int or not 1 <= runs <= 10000:
        raise ValueError("Replay runs must be an integer between 1 and 10000")
    if (not isinstance(witness, dict) or type(witness.get("schema_version")) is not int
            or witness["schema_version"] != 1 or witness.get("platform") != backend.platform):
        raise ValueError("Unsupported witness schema or platform")
    if witness.get("completion_policy") != backend.completion_policy:
        raise ValueError("Witness completion policy differs from this adapter; regenerate the witness")
    campaign = Campaign(**witness["campaign"])
    if witness.get("runner_sha256") != backend.fingerprint(campaign):
        raise ValueError("Witness runner fingerprint differs from this build")
    encoded = witness["constraints"]
    if not isinstance(encoded, dict):
        raise ValueError("Invalid replay constraints")
    constraints = {int(index): actor for index, actor in encoded.items()}
    if any(str(int(index)) != str(index) for index in encoded) or len(constraints) != len(encoded):
        raise ValueError("Invalid replay constraint index")
    wanted = witness["failure_rule"]
    if not isinstance(wanted, str) or not wanted:
        raise ValueError("Invalid witness failure predicate")
    result = {"schema_version": 1, "platform": backend.platform, "scenario": campaign.scenario,
              "variant": campaign.variant, "bounds": campaign.__dict__, "bound": witness["bound"],
              "constraints": constraints, "completion_policy": backend.completion_policy,
              "runner_sha256": witness["runner_sha256"], "failure_rule": wanted,
              "requested_runs": runs, "attempted_runs": 0, "completed_runs": 0,
              "reproduced_runs": 0, "nonreproducing_runs": 0, "inconclusive_runs": 0,
              "trials": []}
    for attempt in range(1, runs + 1):
        trial = backend.run(campaign, witness["bound"], constraints)
        if trial.get("runner_sha256") != witness["runner_sha256"]:
            raise ValueError("Witness runner fingerprint changed during replay")
        if trial.get("completion_policy") != backend.completion_policy or trial.get("platform") != backend.platform:
            raise ValueError("Replay adapter identity changed")
        try:
            observed = violations(trial)
        except ValueError as error:
            trial["execution_status"] = trial["status"]
            trial["status"] = "oracle_error"
            trial["oracle_error"] = str(error)
            observed = []
        reproduced = trial["status"] == "complete" and wanted in {v["rule"] for v in observed}
        result["attempted_runs"] += 1
        result["completed_runs"] += trial["status"] == "complete"
        result["reproduced_runs"] += reproduced
        result["nonreproducing_runs"] += trial["status"] == "complete" and not reproduced
        result["inconclusive_runs"] += trial["status"] != "complete"
        result["trials"].append({"attempt": attempt, "reproduced": reproduced,
                                 "violations": observed, "trial": trial})
    result["reproduction_rate"] = f"{result['reproduced_runs']}/{result['attempted_runs']}"
    result["reproduced"] = result["reproduced_runs"] == runs
    result["status"] = ("reproduced" if result["reproduced"] else "partial_reproduction"
                        if result["reproduced_runs"] else "not_reproduced")
    return result

