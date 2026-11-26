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
from .report import write_report, write_replay_report, write_comparison

SCOPE = "final-gateway-session-v1"


def fingerprint():
    names = ("recovery.py", "recovery_cli.py", "recovery_search.py", "engine.py", "contracts.py", "evidence.py", "process_backend.py")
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
            ledger=Window(window).publications
            trial["publisher_inputs_sha256"]=digest(sorted((stream,source,seq,payload) for (stream,source,seq),payload in ledger.items()))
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


def audit(report_path):
    from .evidence import _Files, _campaign
    files, issues, cases = _Files(report_path.parent), [], []
    try:
        report = files.json(report_path.name)
        check_header(report, "recovery-search")
        need(report.get("scenario") == "gateway" and report.get("platform") in {"qnx", "posix-process"}, "Unsupported recovery search platform/profile")
        value = report["recovery_context"]
        oracle = Oracle(value)
        publisher_inputs=set()

        def validate(trial):
            candidate = deepcopy(trial)
            if trial.get("status") in {"recovery_inconclusive", "oracle_error"} and trial.get("execution_status") == "complete":
                candidate["status"] = "complete"
            for key in ("recovery_assessment", "execution_status", "oracle_error", "publisher_inputs_sha256"):
                candidate.pop(key, None)
            findings = oracle(candidate)
            for key in ("status", "recovery_assessment", "execution_status", "oracle_error", "publisher_inputs_sha256"):
                need(digest(candidate.get(key)) == digest(trial.get(key)), "Recorded live assessment differs from the pinned contract observations")
            if candidate.get("publisher_inputs_sha256"):
                publisher_inputs.add(candidate["publisher_inputs_sha256"])
            return findings

        cases.append(_campaign(files, report["scenario"], report["variant"], report["platform"],
                               artifact_prefix="", report_name=report_path.name, project_profile=False,
                               allow_incomplete=True, elapsed_seconds=report.get("elapsed_seconds"),
                               validator=validate, expected_checker=fingerprint()))
        cases[-1]["publisher_inputs_sha256"]=sorted(publisher_inputs)
        if report.get("failure"):
            witness = files.json("witness.json")
            check_header(witness, "recovery-witness")
            need(digest(witness) == digest(make_witness(report)), "Witness differs from the recorded failure, reduction or contract")
            if (files.root/"replay.json").exists():
                replayed = files.json("replay.json")
                check_header(replayed, "recovery-replay")
                need(replayed["recovery_context_sha256"] == report["recovery_context_sha256"] and
                     replayed.get("failure_subject") == witness["failure_subject"], "Replay changed the recovery context or receiver predicate")
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        issues.append(dict(message=str(error)))
    return dict(schema_version=1, mode="recovery-search", passed=not issues, issues=issues, cases=cases,
                artifacts_sha256=files.hashes,
                scope="Reconstructed search frontier, live data contracts, reduction and any colocated replay. Internal consistency, not record-origin authentication or new target execution.")


def compatible(before, after):
    fields = ("platform", "scenario", "completion_policy", "checker_sha256", "recovery_context_sha256",
              "fault_placement_domain", "target", "control_transport", "restart_kind", "consumer_execution")
    need(all(before.get(k) == after.get(k) for k in fields) and
         {k:v for k,v in before["bounds"].items() if k != "variant"} == {k:v for k,v in after["bounds"].items() if k != "variant"},
         "Recovery comparison requires identical policy, reference, scope, bounds, fault domain and execution platform")


def matching_inputs(before_audit,after_audit):
    left=before_audit["cases"][0].get("publisher_inputs_sha256",[])
    right=after_audit["cases"][0].get("publisher_inputs_sha256",[])
    need(len(left)==len(right)==1 and left==right,
         "Repair comparison requires one matching publisher input ledger; changed or varying workloads are inconclusive")


def compare(before_path, after_path, output=None):
    before, before_hash = document(before_path)
    after, after_hash = document(after_path)
    audits=[]
    for path, data, expected in ((before_path, before, before_hash), (after_path, after, after_hash)):
        check_header(data, "recovery-search")
        checked = audit(path)
        need(checked["passed"], "Recovery comparison requires consistent search evidence: " + str(checked["issues"][:1]))
        need(checked["artifacts_sha256"].get(path.name) == expected, "Recovery report changed during comparison")
        audits.append(checked)
    compatible(before, after)
    matching_inputs(*audits)
    violation = before["status"] == "failure" and bool((before.get("failure") or {}).get("violations"))
    confirmed = violation and after["status"] == "clean_within_bounds"
    summary = dict(scenario=before["scenario"], platform=before["platform"], before=before["status"], after=after["status"],
                   baseline_contains_violation=violation, repair_confirmed_within_bounds=confirmed,
                   recovery_context_sha256=before["recovery_context_sha256"], semantic_scope=SCOPE,
                   publisher_inputs_sha256=audits[0]["cases"][0]["publisher_inputs_sha256"][0])
    if output:
        prepare_empty_directory(output)
        write_comparison(output, before, after, summary)
    print(json.dumps(summary))
    return 2 if not violation else 0 if confirmed else 1 if after["status"] == "failure" else 2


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
    if args.command in {"audit", "compare"}:
        path = args.acceptance if args.command == "audit" else args.before
        if not path.is_file():
            return None
        data = document(path)[0]
        is_recovery = isinstance(data, dict) and data.get("kind") == "recovery-search"
        if args.command == "compare":
            other = document(args.after)[0]
            is_recovery |= isinstance(other, dict) and other.get("kind") == "recovery-search"
        if not is_recovery:
            return None
        need(not args.backend and not args.target and not args.remote_dir and not args.runners and not requested_build,
             "Recovery audit/compare check stored data; omit target/build options")
        if args.command == "compare":
            return compare(args.before, args.after, args.output)
        result = audit(args.acceptance)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x") as stream:
                stream.write(json.dumps(result, indent=2)+"\n")
        print(json.dumps(result, indent=2))
        return 0 if result["passed"] else 2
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
