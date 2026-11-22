from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import yaml

from .engine import Campaign, LocalBackend, explore, reduce_failure, replay_witness
from .report import write_report, write_replay_report


def load_campaign(path: Path) -> Campaign:
    return Campaign.from_dict(yaml.safe_load(path.read_text()))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="interleave")
    parser.add_argument("--build-dir", type=Path, default=Path("build"))
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Search compiled scenario checkpoint orders")
    run.add_argument("campaign", type=Path)
    run.add_argument("--output", type=Path, required=True)
    replay = commands.add_parser("replay", help="Recheck a generated witness")
    replay.add_argument("witness", type=Path)
    replay.add_argument("--runs", type=int, default=20, help="Fresh replay attempts (default: 20)")
    replay.add_argument("--output", type=Path, help="Report directory (default: witness directory)")
    compare = commands.add_parser("compare", help="Compare compatible raw campaign reports")
    compare.add_argument("before", type=Path)
    compare.add_argument("after", type=Path)
    args = parser.parse_args(argv)
    try:
        backend = LocalBackend(args.build_dir)
        if args.command == "run":
            campaign = load_campaign(args.campaign)
            result = explore(campaign, backend)
            if result["failure"]:
                result["reduction"] = reduce_failure(campaign, backend, result["failure"])
                witness = {"schema_version": 1, "campaign": campaign.__dict__,
                           "bound": result["failure"]["bound"],
                           "constraints": result["reduction"]["constraints"],
                           "failure_rule": result["reduction"]["failure_rule"],
                           "platform": result["platform"],
                           "completion_policy": result["completion_policy"],
                           "runner_sha256": result["failure"]["trial"]["runner_sha256"]}
                args.output.mkdir(parents=True, exist_ok=True)
                (args.output / "witness.json").write_text(json.dumps(witness, indent=2) + "\n")
            write_report(args.output, result)
            print(json.dumps({"status": result["status"], "platform": result["platform"],
                              "trials": result["total_trials"],
                              "first_failing_bound": result["failure"]["bound"] if result["failure"] else None,
                              "search_necessity_gate": result.get("search_necessity_gate"),
                              "levels": result["levels"]}))
            return 1 if result["status"] == "failure" else 0 if result["status"] == "clean_within_bounds" else 2
        if args.command == "replay":
            witness = json.loads(args.witness.read_text())
            result = replay_witness(witness, backend, args.runs)
            write_replay_report(args.output or args.witness.parent, result)
            print(json.dumps({key: value for key, value in result.items() if key != "trials"}))
            return 0 if result["reproduced"] else 2
        old = json.loads(args.before.read_text())
        new = json.loads(args.after.read_text())
        old_bounds = {k: v for k, v in old["bounds"].items() if k != "variant"}
        new_bounds = {k: v for k, v in new["bounds"].items() if k != "variant"}
        if (old_bounds != new_bounds or old["platform"] != new["platform"]
                or old["completion_policy"] != new["completion_policy"]):
            raise ValueError("Comparison requires matching scenario, bounds, platform, and completion policy")
        baseline_failure = old.get("failure")
        baseline_has_violation = (old["status"] == "failure" and isinstance(baseline_failure, dict)
                                  and bool(baseline_failure.get("violations")))
        repaired = baseline_has_violation and new["status"] == "clean_within_bounds"
        print(json.dumps({"scenario": old["scenario"], "platform": old["platform"],
                          "before": old["status"], "after": new["status"],
                          "baseline_contains_violation": baseline_has_violation,
                          "repair_confirmed_within_bounds": repaired}))
        if not baseline_has_violation:
            return 2
        return 0 if repaired else 1 if new["status"] == "failure" else 2
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as error:
        print(f"interleave: {error}", file=sys.stderr)
        return 2

