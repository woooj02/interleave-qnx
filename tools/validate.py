#!/usr/bin/env python3
"""Run declared acceptance on an explicit platform and retain every observation."""
import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys

from interleave.engine import Campaign, explore, make_witness, reduce_failure, replay_witness
from interleave.operations import benchmark
from interleave.process_backend import ProcessBackend
from interleave.report import write_report, write_replay_report, write_comparison


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--target", help="Configured QNX SSH host alias")
    mode.add_argument("--local", action="store_true", help="Verify Linux processes; does not establish QNX execution")
    parser.add_argument("--remote-dir")
    parser.add_argument("--build-dir", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=20)
    args = parser.parse_args()
    build = args.build_dir or Path("build" if args.local else "build-qnx")
    args.output.mkdir(parents=True, exist_ok=True)
    with ProcessBackend(build, target=args.target, remote_dir=args.remote_dir) as backend:
        probes = {}
        binaries = ("interleave-control-probe",) if args.local else ("interleave-checkpoint-probe", "interleave-control-probe")
        for binary in binaries:
            if args.local:
                command = [str((build / binary).resolve())]
            else:
                command = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "--",
                           args.target, shlex.quote(args.remote_dir.rstrip("/") + "/" + binary)]
            run = subprocess.run(command, capture_output=True, text=True, timeout=30)
            if run.returncode:
                raise ValueError("Control probe failed; check target capabilities and runtime")
            result = json.loads(run.stdout)
            probes[binary] = result
            if result.get("platform") != backend.platform or not result.get("passed"):
                raise ValueError("Control probe did not establish a successful execution on the requested platform")
            if not args.local and "receive_handle_bytes" in result and result["receive_handle_bytes"] != 8:
                raise ValueError("Target probe did not preserve QNX 8 receive-ID width")
        (args.output / "probes.json").write_text(json.dumps(probes, indent=2) + "\n")
        performance = benchmark(backend, "registry", args.runs, 3, args.output / "throughput")
        checks = {"control_probes": True, "throughput": not performance["inconclusive_runs"]}
        for scenario in ("registry", "gateway"):
            observed = {}
            for variant in ("faulty", "fixed"):
                campaign = Campaign(scenario, variant)
                directory = args.output / f"{scenario}-{variant}"
                directory.mkdir(parents=True, exist_ok=True)
                with (directory / "trials.jsonl").open("w") as journal:
                    def record_trial(event):
                        journal.write(json.dumps(event) + "\n")
                        journal.flush()
                    result = explore(campaign, backend, record_trial)
                    if result["failure"]:
                        result["reduction"] = reduce_failure(campaign, backend, result["failure"], record_trial)
                result["trial_journal"] = "trials.jsonl"
                if result["failure"]:
                    witness = make_witness(result)
                    directory.mkdir(parents=True, exist_ok=True)
                    (directory / "witness.json").write_text(json.dumps(witness, indent=2) + "\n")
                    replay = replay_witness(witness, backend, args.runs)
                    write_replay_report(directory, replay)
                    checks[f"{scenario}_{variant}_replay"] = replay["reproduced"]
                write_report(directory, result)
                observed[variant] = result
                checks[f"{scenario}_{variant}"] = (result["status"] == "failure" and result.get("search_necessity_gate")
                                                    if variant == "faulty" else result["status"] == "clean_within_bounds")
                print(json.dumps({"case": f"{scenario}-{variant}", "status": result["status"],
                                  "trials": result["total_trials"], "platform": result["platform"]}), flush=True)
            comparison = {"platform": backend.platform, "scenario": scenario, "baseline_contains_violation": observed["faulty"]["status"] == "failure",
                          "repair_confirmed_within_bounds": checks[f"{scenario}_faulty"] and checks[f"{scenario}_fixed"],
                          "before": observed["faulty"]["status"], "after": observed["fixed"]["status"]}
            write_comparison(args.output / f"{scenario}-comparison", observed["faulty"], observed["fixed"], comparison)
        summary = {"schema_version": 1, "platform": backend.platform, "checks": checks, "passed": all(checks.values())}
        (args.output / "acceptance.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps(summary))
        return 0 if summary["passed"] else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Acceptance incomplete: {error}", file=sys.stderr)
        raise SystemExit(2)
