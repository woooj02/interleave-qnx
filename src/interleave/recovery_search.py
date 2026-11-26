"""Declared recovery contracts as live search oracles, with no policy inference."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import time

from .artifacts import prepare_empty_directory
from .contracts import violations
from .engine import Campaign, explore
from .recovery import Window, assess, digest, need, specifications
from .recovery_cli import document, process_window
from .report import write_report

SCOPE = "final-gateway-session-v1"


def fingerprint():
    names = ("recovery.py", "recovery_cli.py", "recovery_search.py", "engine.py", "contracts.py")
    return digest({name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in names})


def context(contract, reference=None):
    specifications(contract)
    if reference is not None:
        Window(reference)
    return deepcopy(dict(scope=SCOPE, contract=contract, reference=reference))


def validate_context(value, expected=None):
    need(isinstance(value, dict) and set(value) == {"scope", "contract", "reference"} and value["scope"] == SCOPE,
         "Unsupported recovery search context")
    context(value["contract"], value["reference"])
    need(expected is None or digest(value) == expected, "Recovery search context changed")
    return value


def predicate(finding):
    # The same rule on another stream/receiver is a different failure predicate.
    return "recovery:" + digest([finding["stream"], finding["consumer"], finding["rule"]])


class Oracle:
    def __init__(self, value):
        self.context = deepcopy(validate_context(value))

    def __call__(self, trial):
        if trial.get("status") != "complete":
            return []
        try:
            # Validate the underlying observation structure. Its historical
            # example-specific freshness findings do not choose the new policy.
            violations(trial)
            window = process_window(trial, dict(origin="live-search"))
            result = assess(window, self.context["contract"], self.context["reference"])
            trial["recovery_assessment"] = result
            findings = [dict(**{k:v for k,v in row.items() if k != "rule"},
                             contract_rule=row["rule"], rule=predicate(row)) for row in result["violations"]]
            if not findings and result["status"] == "inconclusive":
                trial["execution_status"], trial["status"] = "complete", "recovery_inconclusive"
            return findings
        except (ValueError, KeyError, TypeError, IndexError) as error:
            trial["execution_status"], trial["status"] = trial.get("status", "unknown"), "oracle_error"
            trial["oracle_error"] = str(error)
            return []


def run(campaign, backend, value, output, progress):
    need(campaign.scenario == "gateway", "Live data contracts currently require the gateway process observation interface")
    need(backend.platform in {"qnx", "posix-process"}, "Live recovery contracts require a real process backend")
    oracle = Oracle(value)
    prepare_empty_directory(output)
    started = time.monotonic()
    with (output / "trials.jsonl").open("x") as journal:
        def record(event):
            journal.write(json.dumps(event) + "\n")
            journal.flush()
            progress(event)
        result = explore(campaign, backend, record, oracle=oracle, checker_sha256=fingerprint())
    result.update(kind="recovery-search", recovery_context=oracle.context, recovery_context_sha256=digest(oracle.context),
                  trial_journal="trials.jsonl", elapsed_seconds=time.monotonic()-started,
                  semantic_scope="Live contract checks over the final session of each executed gateway process trial. No claim about omitted setup sessions or arbitrary uninstrumented services.")
    write_report(output, result)
    print(json.dumps(dict(status=result["status"], platform=result["platform"], trials=result["total_trials"],
                          search_necessity_gate=result.get("search_necessity_gate"), scope=SCOPE)))
    return 1 if result["status"] == "failure" else 0 if result["status"] == "clean_within_bounds" else 2


def dispatch(args, requested_build, progress):
    if args.command != "run" or not args.recovery_contract:
        if args.command == "run" and args.recovery_reference:
            raise ValueError("--recovery-reference requires --recovery-contract")
        return None
    import yaml
    from .process_backend import ProcessBackend
    need(args.backend != "threaded", "Recovery contracts require a process backend")
    need(not args.target or args.backend in {None, "qnx-ssh"}, "Target options require qnx-ssh")
    need(args.backend != "qnx-ssh" or args.target, "The QNX backend requires --target and --remote-dir")
    need(not args.remote_dir or args.target, "Remote directory requires a target")
    campaign = Campaign.from_dict(yaml.safe_load(args.campaign.read_text()))
    policy, _ = document(args.recovery_contract)
    reference = document(args.recovery_reference)[0] if args.recovery_reference else None
    with ProcessBackend(requested_build or Path("build"), target=args.target, remote_dir=args.remote_dir, runners=args.runners) as backend:
        return run(campaign, backend, context(policy, reference), args.output, progress)
