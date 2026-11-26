"""Declared recovery contracts as live search oracles, with no policy inference."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from .artifacts import prepare_empty_directory, reserve_replay_output
from .contracts import violations
from .engine import Campaign, explore, reduce_failure, replay_witness
from .recovery import Window, assess, digest, need, specifications
from .recovery_cli import document, process_window
from .report import write_report, write_replay_report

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


def make_witness(report):
    failure = report["failure"]
    reduced = report.get("reduction")
    subject = {key: failure["violations"][0][key] for key in ("stream", "consumer", "contract_rule")}
    return dict(schema_version=1, kind="recovery-witness", campaign=reduced["campaign"] if reduced else report["bounds"], bound=failure["bound"],
                constraints=reduced["constraints"] if reduced else failure["constraints"],
                restart_at=reduced["restart_at"] if reduced else failure["restart_at"], failure_rule=failure["violations"][0]["rule"],
                failure_subject=subject, platform=report["platform"], completion_policy=report["completion_policy"],
                runner_sha256=failure["trial"]["runner_sha256"], source_manifest=report["source_manifest"],
                checker_sha256=report["checker_sha256"], recovery_context=report["recovery_context"],
                recovery_context_sha256=report["recovery_context_sha256"])


def check_header(value, kind):
    need(value.get("schema_version") == 1 and type(value["schema_version"]) is int and value.get("kind") == kind,
         "Unsupported recovery artifact")
    validate_context(value["recovery_context"], value.get("recovery_context_sha256"))
    need(value.get("recovery_context_sha256") == digest(value["recovery_context"]), "Recovery artifact lacks its context hash")
    need(value.get("checker_sha256") == fingerprint(), "Recovery checker differs from this version; regenerate the artifact")


def replay(witness, backend, runs, output, progress):
    check_header(witness, "recovery-witness")
    subject = witness.get("failure_subject")
    need(isinstance(subject, dict) and set(subject) == {"stream", "consumer", "contract_rule"}, "Witness failure subject is missing")
    need(witness["failure_rule"] == predicate(dict(stream=subject["stream"], consumer=subject["consumer"], rule=subject["contract_rule"])),
         "Witness failure predicate differs from its receiver/rule")
    with reserve_replay_output(output):
        descriptor, _ = tempfile.mkstemp(prefix="replay-attempts-", suffix=".jsonl", dir=output)
        with os.fdopen(descriptor, "w") as journal:
            def record(event):
                journal.write(json.dumps(event) + "\n")
                journal.flush()
                progress(event)
            result = replay_witness(witness, backend, runs, record, oracle=Oracle(witness["recovery_context"]), checker_sha256=fingerprint())
        result.update(kind="recovery-replay", recovery_context=witness["recovery_context"],
                      recovery_context_sha256=witness["recovery_context_sha256"], failure_subject=subject,
                      checker_sha256=fingerprint())
        write_replay_report(output, result)
    print(json.dumps({key:result[key] for key in ("status", "platform", "reproduction_rate", "requested_runs", "inconclusive_runs", "failure_rule")}))
    return 0 if result["reproduced"] else 2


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
        if result["failure"]:
            result["reduction"] = reduce_failure(campaign, backend, result["failure"], record, oracle=oracle)
    result.update(kind="recovery-search", recovery_context=oracle.context, recovery_context_sha256=digest(oracle.context),
                  trial_journal="trials.jsonl", elapsed_seconds=time.monotonic()-started,
                  semantic_scope="Live contract checks over the final session of each executed gateway process trial. No claim about omitted setup sessions or arbitrary uninstrumented services.")
    if result["failure"]:
        (output / "witness.json").write_text(json.dumps(make_witness(result), indent=2)+"\n")
    write_report(output, result)
    print(json.dumps(dict(status=result["status"], platform=result["platform"], trials=result["total_trials"],
                          search_necessity_gate=result.get("search_necessity_gate"), scope=SCOPE,
                          reduction={key:result["reduction"][key] for key in ("before", "after", "minimality")} if result.get("reduction") else None)))
    return 1 if result["status"] == "failure" else 0 if result["status"] == "clean_within_bounds" else 2


def dispatch(args, requested_build, progress):
    witness = document(args.witness)[0] if args.command == "replay" else None
    if witness and isinstance(witness, dict) and witness.get("kind") == "recovery-witness":
        check_header(witness, "recovery-witness")  # Check context before preparing any target session.
    elif args.command != "run" or not args.recovery_contract:
        if args.command == "run" and args.recovery_reference:
            raise ValueError("--recovery-reference requires --recovery-contract")
        return None
    import yaml
    from .process_backend import ProcessBackend
    need(args.backend != "threaded", "Recovery contracts require a process backend")
    need(not args.target or args.backend in {None, "qnx-ssh"}, "Target options require qnx-ssh")
    need(args.backend != "qnx-ssh" or args.target, "The QNX backend requires --target and --remote-dir")
    need(not witness or witness["platform"] != "qnx" or args.target, "QNX witness replay requires its QNX target")
    need(not args.remote_dir or args.target, "Remote directory requires a target")
    with ProcessBackend(requested_build or Path("build"), target=args.target, remote_dir=args.remote_dir, runners=args.runners) as backend:
        if witness:
            return replay(witness, backend, args.runs, args.output or args.witness.parent, progress)
        campaign = Campaign.from_dict(yaml.safe_load(args.campaign.read_text()))
        policy, _ = document(args.recovery_contract)
        reference = document(args.recovery_reference)[0] if args.recovery_reference else None
        return run(campaign, backend, context(policy, reference), args.output, progress)
