"""Create a first campaign and run the repository's end-to-end example."""
from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import webbrowser

from .artifacts import prepare_empty_directory
from .operations import ROOT
from .sync import SyncCampaign


def init_campaign(program, workers, failure_exits, output):
    campaign = SyncCampaign(program, workers, failure_exits=failure_exits)
    value = dict(schema_version=2, application=dict(program=program, workers=workers),
                 expectation=dict(failure_exits=list(campaign.failure_exits)),
                 bounds=dict(max_preemptions=1, max_grants=1000, max_trials=500,
                             max_seconds=300, trial_timeout=30))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
    return dict(status="campaign_created", campaign=str(output),
                next_step="Build your pthread test normally for QNX, stage it with interleave deploy --program, then run this campaign.",
                scope="Private worker mutex operations after main's first join; condition waits and main/worker interaction are unsupported.")


def quickstart(output: Path, *, native=False, sdk_root=None, open_review=True):
    if not (ROOT / "tools/validate.py").is_file():
        raise ValueError("Quickstart requires a repository checkout installed with pip install -e .")
    output = output.resolve()
    prepare_empty_directory(output)
    environment = dict(os.environ)
    owns_guest = False
    vm = [sys.executable, str(ROOT / "tools/qnx_vm.py")]
    sdk = ["--sdk-root", str(sdk_root.resolve())] if sdk_root else []
    with (output / "quickstart.log").open("x") as log:
        def run(command, *, stage, capture=False):
            print(stage + "…", file=sys.stderr)
            log.write("\n[quickstart] " + stage + "\n")
            log.flush()
            result = subprocess.run(command, cwd=ROOT, env=environment,
                                    stdout=subprocess.PIPE if capture else log,
                                    stderr=log, text=True)
            if capture:
                log.write(result.stdout)
                log.flush()
            if result.returncode:
                raise ValueError("Quickstart stopped at " + stage + "; inspect quickstart.log in the selected output directory")
            return json.loads(result.stdout) if capture else None

        try:
            run([sys.executable, str(ROOT / "tools/fetch_dependencies.py")], stage="Verify pinned dependencies")
            if native:
                # Never stop or replace a guest that this invocation did not start.
                if run(vm + ["status"], stage="Check project guest availability", capture=True)["status"] != "not_running":
                    raise ValueError("The project guest is already running; stop it before a fresh native quickstart")
                run([sys.executable, str(ROOT / "tools/build_qnx.py"), *sdk], stage="Cross-build the QNX applications")
                owns_guest = True  # Includes cleanup if launch succeeds but its final check fails.
                started = run(vm + ["start", "--cpus", "1", *sdk], stage="Start the private QNX guest", capture=True)
                if started["status"] != "started":
                    owns_guest = False
                    raise ValueError("Another session started the guest; no existing guest was stopped")
                environment["INTERLEAVE_SSH_CONFIG"] = str(ROOT / ".cache/qnx-native/ssh/config")
                # Boot and key exchange take longer under a low CPU quota. Use
                # the transport's connection allowance rather than repeatedly
                # aborting a healthy guest during its SSH handshake.
                deadline = time.monotonic() + 180
                while True:
                    try:
                        ready = subprocess.run(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                                                "-F", environment["INTERLEAVE_SSH_CONFIG"], "--", "interleave-native", "true"],
                                               stdout=log, stderr=log, timeout=15).returncode == 0
                    except subprocess.TimeoutExpired:
                        ready = False
                    if ready:
                        break
                    if time.monotonic() >= deadline:
                        raise ValueError("The QNX guest did not become ready; inspect quickstart.log")
                    time.sleep(.5)
                release = run([sys.executable, "-m", "interleave", "--build-dir", "build-qnx",
                               "--target", "interleave-native", "--remote-dir", "/tmp/interleave",
                               "deploy"], stage="Deploy and verify application identities", capture=True)["remote_dir"]
                mode = ["--target", "interleave-native", "--remote-dir", release]
            else:
                run(["cmake", "-S", ".", "-B", "build", "-DCMAKE_BUILD_TYPE=Debug"], stage="Configure the Linux applications")
                run(["cmake", "--build", "build", "--parallel", "1"], stage="Build the Linux applications")
                mode = ["--local"]
            run([sys.executable, str(ROOT / "tools/validate.py"), *mode,
                 "--output", str(output / "acceptance")], stage="Find failures, replay them, and check repairs")
            run([sys.executable, "-m", "interleave", "review", str(output / "acceptance"),
                 "--output", str(output / "review")], stage="Create the offline review")
        finally:
            if owns_guest:
                # qnx_vm uses the project's private QMP endpoint, never a process-name kill.
                run(vm + ["stop"], stage="Stop the private QNX guest", capture=True)
    review = output / "review/index.html"
    opened = bool(webbrowser.open(review.as_uri())) if open_review else False
    return dict(status="complete", platform="qnx" if native else "posix-process",
                review=str(review), browser_opened=opened, guest_stopped=owns_guest)
