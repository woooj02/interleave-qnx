#!/usr/bin/env python3
"""Capture a bounded QNX kernel trace around replay without claiming correlation."""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys
import time

from interleave.engine import Campaign, replay_witness
from interleave.process_backend import ProcessBackend
from interleave.report import write_replay_report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("witness", type=Path)
    parser.add_argument("--target", required=True)
    parser.add_argument("--remote-dir", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--seconds", type=int, default=20)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 60 or not 1 <= args.runs <= 10000:
        raise ValueError("Invalid trace duration or replay count")
    witness = json.loads(args.witness.read_text())
    if witness.get("platform") != "qnx":
        raise ValueError("Kernel capture requires a generated QNX witness, not a host fixture")
    with ProcessBackend(Path("build-qnx"), target=args.target, remote_dir=args.remote_dir) as backend:
        campaign = Campaign(**witness["campaign"])
        if backend.fingerprint(campaign) != witness["runner_sha256"]:
            raise ValueError("Target binary differs from the witness")
        args.output.mkdir(parents=True, exist_ok=True)
        trace = args.output / "kernel.kev"
        # The logger exits on its own bounded duration/file limit. No remote PID
        # is retained or signalled, avoiding stale-PID shutdown of another process.
        remote = shlex.join(["tracelogger", "-w", "-n0", "-s", str(args.seconds), "-S", "32M", "-f", "-"])
        command = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "--", args.target, remote]
        logger = None
        with trace.open("wb", buffering=0) as stream, (args.output / "trace.stderr").open("wb") as errors:
            try:
                logger = subprocess.Popen(command, stdout=stream, stderr=errors)
                deadline = time.monotonic() + 10
                while logger.poll() is None and trace.stat().st_size == 0 and time.monotonic() < deadline:
                    time.sleep(.05)
                if logger.poll() is not None or not trace.stat().st_size:
                    raise ValueError("Trace capture did not start; check root access and the instrumented QNX kernel")
                result = replay_witness(witness, backend, args.runs)
                status = logger.wait(timeout=args.seconds + 10)
                if status != 0 or not trace.stat().st_size:
                    raise ValueError("Trace logger did not complete successfully")
            finally:
                if logger is not None and logger.poll() is None:
                    logger.terminate()
                    try:
                        logger.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        logger.kill()
                        logger.wait(timeout=3)
        result["kernel_trace"] = {"path": trace.name, "sha256": hashlib.sha256(trace.read_bytes()).hexdigest(),
                                  "size_bytes": trace.stat().st_size, "requested_seconds": args.seconds,
                                  "mode": "wide", "file_limit": "32M", "correlation": "not_yet_verified",
                                  "scope": "session capture; individual trials must be correlated before making a trace claim"}
        write_replay_report(args.output, result)
        print(json.dumps({"platform": "qnx", "reproduction_rate": result["reproduction_rate"],
                          "kernel_trace": result["kernel_trace"]}))
        return 0 if result["reproduced"] else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Kernel trace evidence incomplete: {error}", file=sys.stderr)
        raise SystemExit(2)
