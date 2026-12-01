"""Prerequisite inspection, target deployment, and observed trial throughput."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import time

from .engine import Campaign
from .artifacts import prepare_empty_directory

ROOT = Path(__file__).resolve().parents[2]


def qemu_environment() -> tuple[Path | None, dict]:
    environment = dict(os.environ)
    system = shutil.which("qemu-system-x86_64")
    bundled = ROOT / ".cache/tools/root"
    binary = bundled / "usr/bin/qemu-system-x86_64"
    if system:
        return Path(system), environment
    if binary.is_file():
        directories = [str(bundled / part) for part in ("usr/lib/x86_64-linux-gnu", "lib/x86_64-linux-gnu")]
        if environment.get("LD_LIBRARY_PATH"):
            directories.append(environment["LD_LIBRARY_PATH"])
        environment["LD_LIBRARY_PATH"] = ":".join(directories)
        return binary, environment
    return None, environment


def doctor() -> dict:
    qnx_host = Path(os.environ.get("QNX_HOST", "/nonexistent"))
    qnx_target = Path(os.environ.get("QNX_TARGET", "/nonexistent"))
    def usable(host, target):
        return (host / "usr/bin/q++").is_file() and (host / "usr/bin/qcc").is_file() and target.is_dir()
    sourced = usable(qnx_host, qnx_target)
    installation = "environment" if sourced else None
    if not sourced:
        for root, label in [(ROOT / ".cache/qnx800", "project-cache"), (Path.home() / "qnx800", "standard-user"),
                            (Path("/opt/qnx800"), "system")]:
            host, target = root / "host/linux/x86_64", root / "target/qnx"
            if (root / "qnxsdp-env.sh").is_file() and usable(host, target):
                qnx_host, qnx_target, installation = host, target, label
                break
    sdk = installation is not None
    qemu, environment = qemu_environment()
    version = None
    if qemu:
        run = subprocess.run([str(qemu), "--version"], env=environment, capture_output=True, text=True, timeout=10)
        version = run.stdout.splitlines()[0] if run.returncode == 0 else None
    return {"schema_version": 1, "qnx_sdp_environment": sourced,
            "qnx_sdp_installed": sdk, "qnx_sdp_installation": installation,
            "qnx_cpp_compiler": (qnx_host / "usr/bin/q++").is_file(),
            "qemu_available": bool(version), "qemu_version": version,
            "qemu_installation": ("project-cache" if qemu and qemu.resolve().is_relative_to(ROOT / ".cache")
                                  else "system" if version else None),
            "cmake_available": bool(shutil.which("cmake")), "ssh_available": bool(shutil.which("ssh")),
            "host_cpp_available": bool(shutil.which("g++") or shutil.which("clang++")),
            "native_prerequisites_ready": bool(sdk and version),
            "license_setup": "https://www.qnx.com/getqnx",
            "next_step": "Build with tools/build_qnx.py and execute native acceptance" if sdk and version else
                         "Install QEMU or configure an existing QNX SSH target" if sdk else
                         "Obtain QNX SDP 8 access, install the SDK and QEMU target image, then source qnxsdp-env.sh"}


def benchmark(backend, scenario: str, runs: int, warmup: int, output: Path) -> dict:
    if type(runs) is not int or not 1 <= runs <= 10000 or type(warmup) is not int or not 0 <= warmup <= 1000:
        raise ValueError("Invalid benchmark run or warm-up count")
    campaign = Campaign(scenario, "fixed", max_preemptions=0)
    prepare_empty_directory(output)
    with (output / "benchmark.json").open("x") as report:
        placement = backend.fault_choices(campaign)[0] if hasattr(backend, "fault_choices") else None
        from .engine import run_trial
        for _ in range(warmup):
            run_trial(backend, campaign, 0, {}, placement)
        started = time.perf_counter()
        trials = [run_trial(backend, campaign, 0, {}, placement) for _ in range(runs)]
        elapsed = time.perf_counter() - started
        durations = sorted(t["duration_seconds"] for t in trials)
        incomplete = sum(t["status"] != "complete" for t in trials)
        timeouts = sum("timeout" in t["status"] or "timeout" in t.get("control_error", "") for t in trials)
        unclassified = sum(t["status"] != "complete" and "timeout" not in t["status"] and
                           "timeout" not in t.get("control_error", "") for t in trials)
        result = {"schema_version": 1, "platform": backend.platform, "scenario": scenario,
                  "runs": runs, "warmup_runs": warmup, "inconclusive_runs": incomplete,
                  "timeout_rate": timeouts / runs if not unclassified else None,
                  "unclassified_errors": unclassified, "p50_seconds": durations[math.ceil(runs * .5) - 1],
                  "p95_seconds": durations[math.ceil(runs * .95) - 1], "quantile_method": "nearest_rank",
                  "elapsed_seconds": elapsed, "completed_trials_per_minute": (runs - incomplete) * 60 / elapsed,
                  "configuration": {"campaign": campaign.__dict__, "target": trials[0].get("target"),
                                    "control_transport": trials[0].get("control_transport"),
                                    "runner_sha256": trials[0]["runner_sha256"]}, "trials": trials}
        report.write(json.dumps(result, indent=2) + "\n")
    return result


def deploy(build_dir: Path, target: str | None, remote_dir: str | None) -> dict:
    if not target or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", target):
        raise ValueError("Deployment requires a configured SSH host alias")
    if not remote_dir or not remote_dir.startswith("/") or any(ch in remote_dir for ch in "\n\r\0"):
        raise ValueError("Deployment requires an absolute remote directory")
    platform = json.loads((build_dir / "target-platform.json").read_text())
    if platform.get("system") != "QNX" or platform.get("architecture") != "x86_64":
        raise ValueError("Deployment requires a QNX x86_64 CMake build, not a host build")
    files = [build_dir / name for name in ("interleave-process-before", "interleave-process-after",
                                         "interleave-checkpoint-probe", "interleave-control-probe")]
    optional = {}
    for profile in ("coid", "notify"):
        pair = [build_dir / f"interleave-{profile}-{variant}" for variant in ("before", "after")]
        if any(file.exists() for file in pair):
            if not all(file.is_file() for file in pair):
                raise ValueError(f"The optional {profile} profile needs both comparison binaries")
            files += pair
            optional[profile] = pair
    digests = {file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in files}
    release = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()[:16]
    destination = remote_dir.rstrip("/") + "/release-" + release
    from .process_backend import ProcessBackend, ssh_command
    ssh = ssh_command(target)
    try:
        subprocess.run(ssh + ["mkdir -p " + shlex.quote(destination)], check=True, capture_output=True, timeout=30)
        for file in files:
            # Stream bytes through SSH; no SFTP/SCP server prerequisite on QNX.
            command = "cat > " + shlex.quote(destination + "/" + file.name) + " && chmod 500 " + shlex.quote(destination + "/" + file.name)
            with file.open("rb") as stream:
                subprocess.run(ssh + [command], stdin=stream, check=True, capture_output=True, timeout=120)
        licenses = [(ROOT / "LICENSE", "LICENSE")]
        for entry in json.loads((ROOT / "benchmarks/score/manifest.json").read_text())["files"]:
            if entry["variant"] == "before" and Path(entry["path"]).name in {"LICENSE", "NOTICE"}:
                licenses.append((ROOT / ".cache/score/before" / entry["path"], "SCORE-" + Path(entry["path"]).name))
        licenses.append((ROOT / ".cache/json/LICENSE.MIT", "JSON-LICENSE.MIT"))
        for file, name in licenses:
            with file.open("rb") as stream:
                subprocess.run(ssh + ["cat > " + shlex.quote(destination + "/" + name)],
                               stdin=stream, check=True, capture_output=True, timeout=30)
    except subprocess.SubprocessError as error:
        raise ValueError("Target deployment failed; check SSH access and the target directory") from error
    with ProcessBackend(build_dir, target=target, remote_dir=destination) as backend:
        for variant, name in (("faulty", "interleave-process-before"), ("fixed", "interleave-process-after")):
            if backend.fingerprint(Campaign("registry", variant)) != digests[name]:
                raise ValueError("Deployed runner fingerprint differs from the local QNX build")
        for profile, pair in optional.items():
            for variant, file in zip(("faulty", "fixed"), pair):
                if backend.fingerprint(Campaign(profile, variant)) != digests[file.name]:
                    raise ValueError(f"Deployed {profile} runner fingerprint differs from the QNX build")
    return {"status": "deployed_and_verified", "release": release, "remote_dir": destination,
            "files": digests, "platform": platform, "verification": "All deployed application runners attested QNX 8 and matched the local SHA256"}
