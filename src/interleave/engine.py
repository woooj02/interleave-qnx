"""Stateless prefix exploration of real compiled scenario executions."""
from __future__ import annotations

from dataclasses import dataclass, replace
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
    max_restarts: int | None = None
    restart_placements: tuple[int, ...] | None = None
    contract: str | None = None

    def __post_init__(self):
        if self.scenario not in {"gateway", "registry", "coid", "notify"} or self.variant not in {"faulty", "fixed"}:
            raise ValueError("Unsupported scenario or variant")
        default_contract = {"gateway": "fresh-only", "registry": "rollback-complete", "coid": "live-connection",
                            "notify": "notified-delivery"}[self.scenario]
        if self.contract is None:
            object.__setattr__(self, "contract", default_contract)
        elif self.contract != default_contract:
            raise ValueError("Unsupported scenario contract")
        if self.max_restarts is None:
            object.__setattr__(self, "max_restarts", int(self.scenario in {"gateway", "coid"}))
        if type(self.max_restarts) is not int or self.max_restarts not in {0, 1} or (self.scenario in {"registry", "notify"} and self.max_restarts):
            raise ValueError("Unsupported restart count")
        if self.restart_placements is not None:
            if (self.scenario not in {"gateway", "coid"} or not self.max_restarts or
                    not isinstance(self.restart_placements, (list, tuple)) or not self.restart_placements or
                    any(type(x) is not int or x not in ({0, 1} if self.scenario == "coid" else {0, 1, 2}) for x in self.restart_placements) or
                    len(set(self.restart_placements)) != len(self.restart_placements)):
                raise ValueError("Unsupported restart placement domain")
            object.__setattr__(self, "restart_placements", tuple(sorted(self.restart_placements)))
        limits = [(self.max_preemptions, 0, 2), (self.max_grants, 1, 1000),
                  (self.max_trials, 1, 100000)]
        if any(type(x) is not int or not lo <= x <= hi for x, lo, hi in limits):
            raise ValueError("Invalid integer search limit")
        if any(type(x) not in {int, float} or not 0 < x <= 86400
               for x in [self.max_seconds, self.trial_timeout]):
            raise ValueError("Invalid time limit")

    @property
    def fault_placements(self) -> tuple[int, ...]:
        if not self.max_restarts:
            return (0,)
        return self.restart_placements or ((0, 1) if self.scenario == "coid" else (0, 2))

    @classmethod
    def from_dict(cls, value: dict) -> "Campaign":
        if not isinstance(value, dict):
            raise ValueError("Campaign must be an object")
        if type(value.get("schema_version")) is not int or value["schema_version"] != 1:
            raise ValueError("Expected schema_version: 1")
        allowed = {"schema_version", "scenario", "variant", "bounds", "contract", "faults"}
        if set(value) - allowed:
            raise ValueError("Unknown campaign fields")
        bounds = value.get("bounds", {})
        if not isinstance(bounds, dict) or set(bounds) - {
            "max_preemptions", "max_grants", "max_trials", "max_seconds", "trial_timeout", "max_restarts"
        }:
            raise ValueError("Unknown or malformed bounds")
        faults = value.get("faults", {})
        if not isinstance(faults, dict) or set(faults) - {"restart_placements"}:
            raise ValueError("Unknown or malformed faults")
        return cls(scenario=value["scenario"], variant=value["variant"], contract=value.get("contract"),
                   restart_placements=faults.get("restart_placements"), **bounds)


class LocalBackend:
    platform = "host-threaded"
    completion_policy = "continue_enabled_else_lowest_v1"

    def __init__(self, build_dir: Path):
        self.build_dir = Path(build_dir)

    def binary(self, campaign: Campaign) -> Path:
        if campaign.scenario in {"coid", "notify"}:
            raise ValueError(f"The {campaign.scenario} profile requires actual QNX kernel execution")
        variant = "before" if campaign.variant == "faulty" else "after"
        binary = self.build_dir / f"interleave-trial-{variant}"
        if not binary.is_file():
            raise ValueError("Trial binary missing; run the documented CMake build first")
        return binary

    def fingerprint(self, campaign: Campaign) -> str:
        return hashlib.sha256(self.binary(campaign).read_bytes()).hexdigest()

    def run(self, campaign: Campaign, bound: int, constraints: dict[int, int]) -> dict:
        if campaign.restart_placements is not None or campaign.max_restarts != int(campaign.scenario == "gateway"):
            raise ValueError("The threaded fixture does not support fault placement; select the process backend")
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
                    "runner_sha256": runner_sha256, "completion_policy": self.completion_policy,
                    "trace_available": False, "restarts": None}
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


def run_trial(backend, campaign: Campaign, bound: int, constraints: dict[int, int], restart_at=None) -> dict:
    if restart_at is None:
        return backend.run(campaign, bound, constraints)
    return backend.run(campaign, bound, constraints, restart_at=restart_at)


def evaluate(trial: dict, validator=None) -> list[dict]:
    try:
        return (validator or violations)(trial)
    except ValueError as error:
        trial["execution_status"] = trial.get("status", "unknown")
        trial["status"] = "oracle_error"
        trial["oracle_error"] = str(error)
        return []


def checker_fingerprint() -> str:
    return hashlib.sha256(Path(__file__).with_name("contracts.py").read_bytes()).hexdigest()


def make_witness(result: dict, *, checker_sha256=None) -> dict:
    failure, reduction = result["failure"], result["reduction"]
    witness = {"schema_version": 1, "campaign": reduction["campaign"], "bound": failure["bound"],
               "constraints": reduction["constraints"], "failure_rule": reduction["failure_rule"],
               "platform": result["platform"], "completion_policy": result["completion_policy"],
               "runner_sha256": failure["trial"]["runner_sha256"], "checker_sha256": checker_sha256 or checker_fingerprint()}
    if reduction.get("restart_at") is not None:
        witness["restart_at"] = reduction["restart_at"]
    if "source_manifest" in result:
        witness["source_manifest"] = result["source_manifest"]
    return witness


def explore(campaign: Campaign, backend, record_trial=None, *, oracle=None, checker_sha256=None) -> dict:
    judge = oracle or evaluate
    started = time.monotonic()
    placements = tuple(backend.fault_choices(campaign)) if hasattr(backend, "fault_choices") else (None,)
    report = {"schema_version": 1, "platform": backend.platform, "scenario": campaign.scenario,
              "variant": campaign.variant, "status": "inconclusive", "total_trials": 0,
              "bounds": campaign.__dict__, "levels": [], "failure": None,
              "completion_policy": backend.completion_policy,
              "fault_search": bool(getattr(backend, "supports_fault_search", False)),
              "fault_placement_domain": list(placements), "checker_sha256": checker_sha256 or checker_fingerprint()}
    for bound in range(campaign.max_preemptions + 1):
        level = {"preemption_bound": bound, "status": "running", "trials": 0,
                 "valid_orders": 0, "placements": []}
        report["levels"].append(level)
        for placement in placements:
            scope = {"restart_at": placement, "trials": 0, "valid_orders": 0, "status": "running"}
            level["placements"].append(scope)
            stack: list[tuple[int, ...]] = [()]
            while stack:
                if report["total_trials"] >= campaign.max_trials or time.monotonic() - started >= campaign.max_seconds:
                    scope["status"] = level["status"] = "budget_exhausted"
                    return report
                prefix = stack.pop()
                trial = run_trial(backend, campaign, bound, dict(enumerate(prefix)), placement)
                report["total_trials"] += 1
                level["trials"] += 1
                scope["trials"] += 1
                for key in ("source_manifest", "target", "control_transport", "restart_kind", "consumer_execution"):
                    if key in trial:
                        report[key] = trial[key]
                issues = judge(trial)
                if record_trial:
                    record_trial({"phase": "search", "trial_number": report["total_trials"], "bound": bound,
                                  "restart_at": placement, "constraints": dict(enumerate(prefix)), "trial": trial})
                if trial["status"] != "complete":
                    scope["status"] = level["status"] = trial["status"]
                    report["inconclusive_trial"] = trial
                    return report
                level["valid_orders"] += 1
                scope["valid_orders"] += 1
                if not issues and "sample_passing_trial" not in report:
                    report["sample_passing_trial"] = trial
                if issues:
                    scope["status"] = level["status"] = "failure_found"
                    lower_clean = all(x["status"] == "complete" for x in report["levels"][:-1])
                    report["status"] = "failure"
                    report["search_necessity_gate"] = lower_clean and bound > 0
                    report["failure"] = {"trial_number": report["total_trials"], "bound": bound,
                                         "restart_at": placement, "violations": issues, "trial": trial,
                                         "constraints": {i: d["actor"] for i, d in enumerate(trial["decisions"])}}
                    return report
                decisions = trial["decisions"]
                path = tuple(d["actor"] for d in decisions)
                # Only branch beyond the supplied prefix; its parent queued the rest.
                for i in range(len(decisions) - 1, len(prefix) - 1, -1):
                    for actor in reversed(decisions[i]["choices"]):
                        if actor != path[i]:
                            stack.append(path[:i] + (actor,))
            scope["status"] = "complete"
        level["status"] = "complete"
    report["status"] = "clean_within_bounds"
    return report


def reduce_failure(campaign: Campaign, backend, failure: dict, record_trial=None, *, oracle=None) -> dict:
    judge = oracle or evaluate
    original = {int(i): a for i, a in failure["constraints"].items()}
    current = dict(original)
    retained = failure["trial"]
    wanted = failure["violations"][0]["rule"]
    rechecked = 0
    changed = True
    budget_exhausted = False
    deadline = time.monotonic() + campaign.max_seconds
    restart_at = failure.get("restart_at")
    while changed and rechecked < campaign.max_trials and time.monotonic() < deadline:
        changed = False
        for index in sorted(current):
            if rechecked >= campaign.max_trials or time.monotonic() >= deadline:
                budget_exhausted = True
                break
            candidate = {i: a for i, a in current.items() if i != index}
            trial = run_trial(backend, campaign, failure["bound"], candidate, restart_at)
            rechecked += 1
            observed = judge(trial)
            accepted = trial["status"] == "complete" and wanted in {v["rule"] for v in observed}
            if record_trial:
                record_trial({"phase": "reduce_constraint", "bound": failure["bound"], "restart_at": restart_at,
                              "constraints": candidate, "removed_index": index, "accepted": accepted, "trial": trial})
            if accepted:
                current, retained, changed = candidate, trial, True
    if changed and (rechecked >= campaign.max_trials or time.monotonic() >= deadline):
        budget_exhausted = True
    fault_rechecked = 0
    fault_removed = False
    if (getattr(backend, "supports_fault_search", False) and campaign.max_restarts
            and rechecked < campaign.max_trials and time.monotonic() < deadline):
        no_restart = replace(campaign, max_restarts=0, restart_placements=None)
        trial = run_trial(backend, no_restart, failure["bound"], current, 0)
        rechecked += 1
        fault_rechecked += 1
        observed = judge(trial)
        accepted = trial["status"] == "complete" and wanted in {v["rule"] for v in observed}
        if record_trial:
            record_trial({"phase": "reduce_fault", "bound": failure["bound"], "restart_at": 0,
                          "constraints": current, "max_restarts": 0, "accepted": accepted, "trial": trial})
        if accepted:
            campaign, retained, restart_at = no_restart, trial, 0
            fault_removed = True
    reduced = len(current) < len(original) or retained["restarts"] < failure["trial"]["restarts"]
    return {"status": "reduced" if reduced else "no_verified_reduction",
            "before": {"executed_grants": len(failure["trial"]["decisions"]),
                       "constraints": len(original), "restarts": failure["trial"]["restarts"]},
            "after": {"executed_grants": len(retained["decisions"]),
                      "constraints": len(current), "restarts": retained["restarts"]},
            "candidates_rechecked": rechecked, "constraints": current, "trial": retained,
            "fault_candidates_rechecked": fault_rechecked, "campaign": campaign.__dict__, "restart_at": restart_at,
            "failure_rule": wanted, "minimality": "not_rechecked_after_fault_removal" if fault_removed else
            "budget_limited" if budget_exhausted else "one_constraint_at_a_time"}


def replay_witness(witness: dict, backend, runs: int = 20, record_attempt=None, *, oracle=None,
                   campaign_type=Campaign, checker_sha256=None) -> dict:
    """Measure the same predicate across fresh executions of one witness."""
    if type(runs) is not int or not 1 <= runs <= 10000:
        raise ValueError("Replay runs must be an integer between 1 and 10000")
    if (not isinstance(witness, dict) or type(witness.get("schema_version")) is not int
            or witness["schema_version"] != 1 or witness.get("platform") != backend.platform):
        raise ValueError("Unsupported witness schema or platform")
    if witness.get("completion_policy") != backend.completion_policy:
        raise ValueError("Witness completion policy differs from this adapter; regenerate the witness")
    expected_checker = checker_sha256 or checker_fingerprint()
    if witness.get("checker_sha256", expected_checker) != expected_checker:
        raise ValueError("Witness contract checker differs from this version")
    campaign = campaign_type(**witness["campaign"])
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
    result["restart_at"] = witness.get("restart_at")
    if "source_manifest" in witness:
        result["source_manifest"] = witness["source_manifest"]
    for attempt in range(1, runs + 1):
        if record_attempt:
            record_attempt({"phase": "replay_attempt_started", "attempt": attempt})
        trial = run_trial(backend, campaign, witness["bound"], constraints, witness.get("restart_at"))
        if trial.get("runner_sha256") != witness["runner_sha256"]:
            raise ValueError("Witness runner fingerprint changed during replay")
        if trial.get("completion_policy") != backend.completion_policy or trial.get("platform") != backend.platform:
            raise ValueError("Replay adapter identity changed")
        if "source_manifest" in witness and trial.get("source_manifest") != witness["source_manifest"]:
            raise ValueError("Witness source manifest differs from this build")
        observed = (oracle or evaluate)(trial)
        reproduced = trial["status"] == "complete" and wanted in {v["rule"] for v in observed}
        result["attempted_runs"] += 1
        result["completed_runs"] += trial["status"] == "complete"
        result["reproduced_runs"] += reproduced
        result["nonreproducing_runs"] += trial["status"] == "complete" and not reproduced
        result["inconclusive_runs"] += trial["status"] != "complete"
        result["trials"].append({"attempt": attempt, "reproduced": reproduced,
                                 "violations": observed, "trial": trial})
        if record_attempt:
            record_attempt({"phase": "replay_attempt_completed", **result["trials"][-1]})
    result["reproduction_rate"] = f"{result['reproduced_runs']}/{result['attempted_runs']}"
    result["reproduced"] = result["reproduced_runs"] == runs
    result["status"] = ("reproduced" if result["reproduced"] else "partial_reproduction"
                        if result["reproduced_runs"] else "not_reproduced")
    return result

