#!/usr/bin/env python3
"""Compare audited logical executions, excluding platform-specific identities."""
import argparse
from itertools import zip_longest
import json
from pathlib import Path

from interleave.evidence import _Files
from interleave.study import audit_study


def projection(event):
    trial = event["trial"]
    return {
        "input": {key: event[key] for key in ("phase", "bound", "restart_at", "constraints", "sampling_seed") if key in event},
        "trial": {key: trial[key] for key in ("scenario", "variant", "status", "completion_policy", "sampling_seed", "restarts", "observations") if key in trial},
        "decisions": [{key: value for key, value in d.items() if key != "receive_handle"} for d in trial["decisions"]],
        "faults": [{key: value for key, value in f.items() if key not in {"terminated_pid", "replacement_pid", "retired_requests"}}
                   for f in trial.get("fault_decisions", [])],
    }


def compare(left, right):
    left, right = Path(left), Path(right)
    audits = [audit_study(path) for path in (left, right)]
    if not all(audit["passed"] for audit in audits):
        raise ValueError("Both studies must pass their retained-evidence audits")
    files = [_Files(path.parent) for path in (left, right)]
    reports = [reader.json(path.name) for reader, path in zip(files, (left, right))]
    if reports[0]["configuration"] != reports[1]["configuration"]:
        raise ValueError("Matching configuration and seeds are required")
    for key in ("source_manifest", "scenario", "variant", "completion_policy"):
        if reports[0]["identity"][key] != reports[1]["identity"][key]:
            raise ValueError("Application source/profile differs between studies")
    count = 0
    for repetition, order in enumerate(reports[0]["configuration"]["method_order"]):
        for method in order:
            name = f"repeat-{repetition:03d}/{method}/trials.jsonl"
            for number, pair in enumerate(zip_longest(*(reader.journal(name) for reader in files)), 1):
                if any(event is None for event in pair) or projection(pair[0]) != projection(pair[1]):
                    raise ValueError(f"Logical projection differs at {name}, line {number}")
                count += 1
    # Ensure the second pass saw exactly the bytes that passed the first audit.
    for reader, audit in zip(files, audits):
        if any(audit["artifacts_sha256"].get(name) != digest for name, digest in reader.hashes.items()):
            raise ValueError("Study changed between its audit and projection comparison")
    return {"schema_version": 1, "passed": True, "matched_trials_including_reduction": count,
            "platforms": [r["identity"]["platform"] for r in reports],
            "case": reports[0]["identity"]["scenario"] + "-" + reports[0]["identity"]["variant"],
            "source_artifacts_sha256": [a["artifacts_sha256"] for a in audits],
            "scope": "Logical checkpoint inputs, decisions, fault actions and application observations. Excludes OS scheduling, timing, PID and receive-handle values; no claim of identical hardware timing."}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("left", type=Path)
    parser.add_argument("right", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.left, args.right)
    if args.output.exists():
        raise ValueError("Use a new output path to preserve earlier evidence")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({key: value for key, value in result.items() if key != "source_artifacts_sha256"}))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit("Projection comparison incomplete: " + str(error)) from None
