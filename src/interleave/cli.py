from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

import yaml

from .engine import Campaign, LocalBackend, explore, reduce_failure, replay_witness, make_witness
from .report import write_report, write_replay_report, write_comparison
from .process_backend import ProcessBackend
from .operations import benchmark, doctor, deploy
from .review import write_review
from .evidence import audit_acceptance, audit_report
from .study import audit_study, compare_schedulers
from .artifacts import prepare_empty_directory, reserve_replay_output
from .progress import Progress


def load_campaign(path: Path) -> Campaign:
    return Campaign.from_dict(yaml.safe_load(path.read_text()))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="interleave")
    parser.add_argument("--build-dir", type=Path)
    parser.add_argument("--backend", choices=["threaded", "process", "qnx-ssh"])
    parser.add_argument("--target", help="Host alias in your local SSH configuration")
    parser.add_argument("--remote-dir", help="Absolute target directory containing the runner binaries")
    parser.add_argument("--runners", nargs=2, metavar=("FAULTY", "FIXED"),
                        help="Executable basenames for process run/replay/benchmark/compare-schedulers")
    parser.add_argument("--completion-policy", choices=["continue_enabled_else_lowest_v1", "qnx_wake_handoff_v1"],
                        help="Process backends: order of unconstrained grants (default continue_enabled_else_lowest_v1; "
                             "qnx_wake_handoff_v1 runs a newly woken worker next, like QNX mutex hand-off). "
                             "Replay uses the witness policy")
    commands = parser.add_subparsers(dest="command", required=True)
    quick = commands.add_parser("quickstart", help="Build, find, replay, verify the repair, and open the review")
    quick.add_argument("--output", type=Path, required=True)
    quick.add_argument("--native", action="store_true", help="Use the licensed QNX SDK and a fresh private QEMU guest")
    quick.add_argument("--sdk-root", type=Path)
    quick.add_argument("--no-open", action="store_true")
    init = commands.add_parser("init", help="Create a campaign for a separately built QNX pthread test")
    init.add_argument("--program", required=True)
    init.add_argument("--workers", type=int, required=True)
    init.add_argument("--failure-exit", type=int, action="append", default=[])
    init.add_argument("--output", type=Path, required=True)
    recover = commands.add_parser("recovery-check", help="Check publisher/receiver observations against a declared recovery contract")
    recover.add_argument("observations", type=Path)
    recover.add_argument("--contract", type=Path, required=True)
    recover.add_argument("--output", type=Path, required=True)
    recover.add_argument("--reference", type=Path, help="Matched reference window for flows declared isolated")
    recovery_pair = commands.add_parser("recovery-compare", help="Check an observed service repair under the same contract and publisher workload")
    recovery_pair.add_argument("before", type=Path)
    recovery_pair.add_argument("candidate", type=Path)
    recovery_pair.add_argument("--contract", type=Path, required=True)
    recovery_pair.add_argument("--reference", type=Path)
    recovery_pair.add_argument("--output", type=Path, required=True)
    observe = commands.add_parser("recovery-export", help="Export a completed native gateway observation window for contract checks")
    observe.add_argument("report", type=Path)
    observe.add_argument("--trial", default="failure", help="failure, reduced, passing, or a search-trial number")
    observe.add_argument("--output", type=Path, required=True)
    recheck = commands.add_parser("recovery-campaign", help="Recheck a declared recovery contract over executed native gateway search windows")
    recheck.add_argument("report", type=Path)
    recheck.add_argument("--contract", type=Path, required=True)
    recheck.add_argument("--output", type=Path, required=True)
    recheck.add_argument("--reference", type=Path, help="Matched reference window for flows declared isolated")
    run = commands.add_parser("run", help="Search compiled scenario checkpoint orders")
    run.add_argument("campaign", type=Path)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--progress", action="store_true", help="Show preparation and trial progress on stderr")
    run.add_argument("--recovery-contract", type=Path, help="Use a declared recovery data contract as the live process-search oracle")
    run.add_argument("--recovery-reference", type=Path, help="Matched observation window for flows declared isolated")
    replay = commands.add_parser("replay", help="Recheck a generated witness")
    replay.add_argument("witness", type=Path)
    replay.add_argument("--runs", type=int, default=20, help="Fresh replay attempts (default: 20)")
    replay.add_argument("--output", type=Path, help="Report directory (default: witness directory)")
    replay.add_argument("--progress", action="store_true", help="Show replay attempts on stderr")
    compare = commands.add_parser("compare", help="Compare compatible raw campaign reports")
    compare.add_argument("before", type=Path)
    compare.add_argument("after", type=Path)
    compare.add_argument("--output", type=Path, help="Save a self-contained before/after report")
    verify = commands.add_parser("verify", help="Search, replay and check a candidate against one fixed recovery contract")
    verify.add_argument("before", type=Path)
    verify.add_argument("after", type=Path)
    verify.add_argument("--recovery-contract", type=Path, required=True)
    verify.add_argument("--recovery-reference", type=Path)
    verify.add_argument("--runs", type=int, default=20)
    verify.add_argument("--output", type=Path, required=True)
    verify.add_argument("--progress", action="store_true")
    commands.add_parser("doctor", help="Check the local SDK, build tools, and QEMU without printing private paths")
    stage = commands.add_parser("deploy", help="Deploy verified QNX build outputs to a versioned directory")
    stage.add_argument("--program", action="append", help="Stage a separately built pthread application")
    stage.add_argument("--license", action="append", default=[])
    stage.add_argument("--progress", action="store_true", help="Show deployment preparation on stderr")
    review = commands.add_parser("review", help="Build an offline walkthrough of matching acceptance evidence")
    review.add_argument("acceptance", type=Path)
    review.add_argument("--candidate", type=Path, help="Matching candidate report for a contract-guided search walkthrough")
    review.add_argument("--output", type=Path, required=True)
    audit = commands.add_parser("audit", help="Reconstruct retained coverage, replay outcomes and evidence consistency")
    audit.add_argument("acceptance", type=Path, help="Acceptance bundle directory or one campaign report.json")
    audit.add_argument("--output", type=Path, help="Save the consistency audit as JSON")
    measure = commands.add_parser("benchmark", help="Measure reset, trial execution, and collection")
    measure.add_argument("--scenario", choices=["registry", "gateway"], default="registry")
    measure.add_argument("--runs", type=int, default=20)
    measure.add_argument("--warmup", type=int, default=3)
    measure.add_argument("--output", type=Path, required=True)
    study = commands.add_parser("compare-schedulers", help="Measure normal, random and bounded policies on the same instrumented workload")
    study.add_argument("campaign", type=Path)
    study.add_argument("--output", type=Path, required=True)
    study.add_argument("--repeats", type=int, default=24)
    study.add_argument("--trials", type=int, default=64, help="Same discovery-trial ceiling for each method")
    study.add_argument("--seed", type=int, default=0)
    study.add_argument("--warmup", type=int, default=3)
    study_audit = commands.add_parser("audit-schedulers", help="Recheck all retained scheduler-comparison trials and summaries")
    study_audit.add_argument("report", type=Path)
    study_audit.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    progress = Progress(getattr(args, "progress", False) or sys.stderr.isatty())
    requested_build = args.build_dir
    args.build_dir = requested_build or Path("build")
    backend = None
    try:
        if args.command in {"recovery-check", "recovery-compare", "recovery-export", "recovery-campaign"}:
            if args.backend or args.target or args.remote_dir or args.runners or requested_build:
                raise ValueError("Recovery observation commands analyze supplied records; omit build and target options")
            from .recovery_cli import check, export, campaign
            if args.command == "recovery-check":
                return check(args.observations, args.contract, args.output, args.reference)
            if args.command == "recovery-compare":
                from .recovery_comparison import compare_windows
                return compare_windows(args.before, args.candidate, args.contract, args.output, args.reference)
            if args.command == "recovery-export":
                return export(args.report, args.trial, args.output)
            return campaign(args.report, args.contract, args.output, args.reference)
        if args.runners and args.command not in {"run", "replay", "verify", "benchmark", "compare-schedulers"}:
            raise ValueError("--runners applies only to process execution commands; use the application's own deployment workflow")
        if args.command == "verify":
            from .verification import dispatch as dispatch_verification
            return dispatch_verification(args, requested_build, progress)
        from .recovery_search import dispatch as dispatch_recovery
        recovery_result = dispatch_recovery(args, requested_build, progress)
        if recovery_result is not None:
            return recovery_result
        from .entrypoints import dispatch_application
        application_result = dispatch_application(args, requested_build)
        if application_result is not None:
            return application_result
        if args.command == "init":
            from .onboarding import init_campaign
            print(json.dumps(init_campaign(args.program, args.workers, args.failure_exit, args.output)))
            return 0
        if args.command == "quickstart":
            from .onboarding import quickstart
            if args.sdk_root and not args.native:
                raise ValueError("--sdk-root applies to --native quickstart")
            print(json.dumps(quickstart(args.output, native=args.native, sdk_root=args.sdk_root, open_review=not args.no_open)))
            return 0
        if args.command == "doctor":
            result = doctor()
            print(json.dumps(result, indent=2))
            return 0 if result["native_prerequisites_ready"] else 2
        if args.command == "deploy":
            progress.note("Transferring runner binaries and verifying target identities")
            print(json.dumps(deploy(args.build_dir, args.target, args.remote_dir)))
            return 0
        if args.command == "review":
            if args.candidate:
                from .contract_review import write_contract_review
                print(json.dumps(write_contract_review(args.acceptance, args.candidate, args.output)))
                return 0
            print(json.dumps(write_review(args.acceptance, args.output)))
            return 0
        if args.command == "audit":
            result = (audit_report(args.acceptance) if args.acceptance.is_file() or args.acceptance.suffix == ".json"
                      else audit_acceptance(args.acceptance))
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(result, indent=2) + "\n")
            print(json.dumps(result, indent=2))
            return 0 if result["passed"] else 2
        if args.command == "audit-schedulers":
            result = audit_study(args.report)
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(result, indent=2) + "\n")
            print(json.dumps(result, indent=2))
            return 0 if result["passed"] else 2
        witness = json.loads(args.witness.read_text()) if args.command == "replay" else None
        selected = args.backend
        if selected is None:
            if args.target:
                selected = "qnx-ssh"
            elif witness:
                selected = {"qnx": "qnx-ssh", "posix-process": "process", "host-threaded": "threaded"}.get(witness.get("platform"))
                if selected is None:
                    raise ValueError("Unsupported witness platform")
            else:
                selected = "process" if args.command in {"run", "benchmark", "compare-schedulers"} else "threaded"
        if selected == "qnx-ssh" and not args.target:
            raise ValueError("The QNX backend requires --target and --remote-dir")
        if selected != "qnx-ssh" and (args.target or args.remote_dir):
            raise ValueError("SSH options require the qnx-ssh backend")
        if selected == "threaded" and args.runners:
            raise ValueError("--runners requires the process or qnx-ssh backend")
        policy = witness.get("completion_policy") if witness and args.command == "replay" else args.completion_policy
        if witness and args.completion_policy and args.completion_policy != policy:
            raise ValueError("Replay uses the witness completion policy")
        if selected == "threaded" and policy not in {None, "continue_enabled_else_lowest_v1"}:
            raise ValueError("The hand-off completion policy requires the process or qnx-ssh backend")
        if args.command in {"run", "replay"}:
            progress.note("Preparing the runner and checking execution identities")
        backend = (LocalBackend(args.build_dir) if selected == "threaded" else
                   ProcessBackend(args.build_dir, target=args.target, remote_dir=args.remote_dir, runners=args.runners,
                                  completion_policy=policy))
        if args.command == "benchmark":
            result = benchmark(backend, args.scenario, args.runs, args.warmup, args.output)
            print(json.dumps({key: value for key, value in result.items() if key != "trials"}))
            return 0 if not result["inconclusive_runs"] else 2
        if args.command == "compare-schedulers":
            result = compare_schedulers(load_campaign(args.campaign), backend, args.output, repeats=args.repeats,
                                        budget=args.trials, seed=args.seed, warmup=args.warmup)
            print(json.dumps({"platform": result["identity"]["platform"], "summary": result["summary"]}, indent=2))
            return 2 if any(b["inconclusive_trials"] for b in result["blocks"]) else 0
        if args.command == "run":
            campaign = load_campaign(args.campaign)
            prepare_empty_directory(args.output)
            with (args.output / "trials.jsonl").open("x") as journal:
                def record_trial(event):
                    journal.write(json.dumps(event) + "\n")
                    journal.flush()
                    progress(event)
                result = explore(campaign, backend, record_trial)
                if result["failure"]:
                    result["reduction"] = reduce_failure(campaign, backend, result["failure"], record_trial)
            result["trial_journal"] = "trials.jsonl"
            if result["failure"]:
                witness = make_witness(result)
                (args.output / "witness.json").write_text(json.dumps(witness, indent=2) + "\n")
            write_report(args.output, result)
            print(json.dumps({"status": result["status"], "platform": result["platform"],
                              "trials": result["total_trials"],
                              "first_failing_bound": result["failure"]["bound"] if result["failure"] else None,
                              "search_necessity_gate": result.get("search_necessity_gate"),
                              "levels": result["levels"]}))
            return 1 if result["status"] == "failure" else 0 if result["status"] == "clean_within_bounds" else 2
        if args.command == "replay":
            directory = args.output or args.witness.parent
            with reserve_replay_output(directory):
                descriptor, name = tempfile.mkstemp(prefix="replay-attempts-", suffix=".jsonl", dir=directory)
                with os.fdopen(descriptor, "w") as journal:
                    def record_attempt(event):
                        journal.write(json.dumps(event) + "\n")
                        journal.flush()
                        progress(event)
                    try:
                        result = replay_witness(witness, backend, args.runs, record_attempt)
                    except KeyboardInterrupt:
                        print("Replay interrupted; retained attempt journal: " + Path(name).name, file=sys.stderr)
                        return 2
                write_replay_report(directory, result)
            print(json.dumps({key: value for key, value in result.items() if key != "trials"}))
            return 0 if result["reproduced"] else 2
        old = json.loads(args.before.read_text())
        new = json.loads(args.after.read_text())
        old_bounds = {k: v for k, v in old["bounds"].items() if k != "variant"}
        new_bounds = {k: v for k, v in new["bounds"].items() if k != "variant"}
        if (old_bounds != new_bounds or old["platform"] != new["platform"]
                or old["completion_policy"] != new["completion_policy"]
                or old.get("checker_sha256") != new.get("checker_sha256")
                or old.get("fault_placement_domain") != new.get("fault_placement_domain")
                or old.get("target") != new.get("target")
                or old.get("control_transport") != new.get("control_transport")
                or old.get("restart_kind") != new.get("restart_kind")):
            raise ValueError("Comparison requires matching scenario, bounds, platform, target identity, control transport, completion policy, and contract checker")
        baseline_failure = old.get("failure")
        baseline_has_violation = (old["status"] == "failure" and isinstance(baseline_failure, dict)
                                  and bool(baseline_failure.get("violations")))
        repaired = baseline_has_violation and new["status"] == "clean_within_bounds"
        if baseline_has_violation:
            for path, report in ((args.before, old), (args.after, new)):
                if report["status"] in {"failure", "clean_within_bounds"}:
                    checked = audit_report(path)
                    if not checked["passed"]:
                        issue = checked["issues"][0]
                        raise ValueError("Comparison evidence failed audit: " + issue["file"] + ": " + issue["message"])
        summary = {"scenario": old["scenario"], "platform": old["platform"],
                   "before": old["status"], "after": new["status"],
                   "baseline_contains_violation": baseline_has_violation,
                   "repair_confirmed_within_bounds": repaired}
        if args.output:
            write_comparison(args.output, old, new, summary)
        print(json.dumps(summary))
        if not baseline_has_violation:
            return 2
        return 0 if repaired else 1 if new["status"] == "failure" else 2
    except KeyboardInterrupt:
        print("interleave: interrupted; check the selected output directory", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as error:
        print(f"interleave: {error}", file=sys.stderr)
        return 2
    finally:
        if hasattr(backend, "close"):
            backend.close()

