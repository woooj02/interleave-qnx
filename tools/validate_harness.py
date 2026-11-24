#!/usr/bin/env python3
"""Install, relocate, build and exercise the standalone registry client."""
import argparse
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

from interleave.cli import main as cli
from interleave.process_backend import ProcessBackend, ssh_command
from interleave.engine import Campaign

ROOT = Path(__file__).resolve().parents[1]


def validate(args):
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)  # Preserve every historical run.
    sdk = output / "installed-sdk"
    client = output / "client"
    build = output / "client-build"
    names = tuple(f"{args.binary_prefix}-{side}" for side in ("before", "after"))
    with ProcessBackend(build, runners=names):
        pass  # Validate both executable basenames before compiling or deploying.
    log = output / "build.log"
    def execute(command, *, qnx=False):
        if qnx and not os.environ.get("QNX_HOST"):
            candidates = ([args.sdk_root / "qnxsdp-env.sh"] if args.sdk_root else
                          [ROOT / ".cache/qnx800/qnxsdp-env.sh", Path.home() / "qnx800/qnxsdp-env.sh"])
            script = next((path for path in candidates if path.is_file()), None)
            if script is None:
                raise ValueError("Source QNX SDP 8 or provide --sdk-root before cross-building")
            command = ["bash", "-c", 'set -e; . "$1" >/dev/null; shift; exec "$@"', "harness-sdk", str(script), *command]
        with log.open("ab") as stream:
            subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=180)
    execute(["cmake", "--install", str(args.build_dir.resolve()), "--prefix", str(output / "original-sdk")])
    (output / "original-sdk").rename(sdk)
    shutil.copytree(ROOT / "examples/registry-client", client,
                    ignore=shutil.ignore_patterns("upstream", "build*", "__pycache__"))
    shutil.copytree(ROOT / ".cache/score", client / "upstream")
    configuration = ["cmake", "-S", str(client), "-B", str(build), "-DCMAKE_PREFIX_PATH=" + str(sdk),
                     "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
                     "-DINTERLEAVE_CLIENT_BINARY_PREFIX=" + args.binary_prefix]
    if args.target:
        configuration += ["-DCMAKE_TOOLCHAIN_FILE=" + str(sdk / "share/interleave-harness/qnx-x86_64.cmake")]
    execute(configuration, qnx=bool(args.target))
    execute(["cmake", "--build", str(build), "--parallel", str(args.jobs)], qnx=bool(args.target))
    compilation = json.loads((build / "compile_commands.json").read_text())
    if not compilation or any(not Path(item["file"]).resolve().is_relative_to(output) for item in compilation):
        raise ValueError("Client compilation unexpectedly depends on checkout source files")
    binaries = {name: hashlib.sha256((build / name).read_bytes()).hexdigest()
                for name in names}
    remote = None
    if args.target:
        # This validator deploys this licensed example, not an arbitrary app.
        # Constructing the backend validates the host alias and remote path.
        release = hashlib.sha256(json.dumps(binaries, sort_keys=True).encode()).hexdigest()[:16]
        remote = args.remote_dir.rstrip("/") + "/release-" + release
        with ProcessBackend(build, target=args.target, remote_dir=remote, runners=names):
            pass
        ssh = ssh_command(args.target)
        subprocess.run(ssh + ["mkdir -p " + shlex.quote(remote)], check=True, capture_output=True, timeout=30)
        files = [(build / name, name) for name in binaries]
        files += [(client / "LICENSE", "LICENSE"), (sdk / "share/interleave-harness/JSON-LICENSE.MIT", "JSON-LICENSE.MIT")]
        files += [(client / "upstream/before" / name, "SCORE-" + name) for name in ("LICENSE", "NOTICE")]
        for file, name in files:
            command = "cat > " + shlex.quote(remote + "/" + name)
            if name in binaries:
                command += " && chmod 500 " + shlex.quote(remote + "/" + name)
            with file.open("rb") as stream:
                subprocess.run(ssh + [command], stdin=stream, capture_output=True, check=True, timeout=60)
    with ProcessBackend(build, target=args.target, remote_dir=remote, runners=names) as backend:
        for variant, name in zip(("faulty", "fixed"), names):
            if backend.fingerprint(Campaign("registry", variant)) != binaries[name]:
                raise ValueError("Client runner differs from its freshly built binary")
    common = ["--build-dir", str(build), "--runners", *names]
    if args.target:
        common += ["--target", args.target, "--remote-dir", remote]
    expected = [
        ("discovery", 1, common + ["run", str(ROOT / "campaigns/registry_faulty.yaml"), "--output", str(output / "faulty")]),
        ("replay", 0, common + ["replay", str(output / "faulty/witness.json"), "--runs", "20"]),
        ("repair", 0, common + ["run", str(ROOT / "campaigns/registry_fixed.yaml"), "--output", str(output / "fixed")]),
        ("audit_faulty", 0, ["audit", str(output / "faulty/report.json"), "--output", str(output / "faulty/audit.json")]),
        ("audit_fixed", 0, ["audit", str(output / "fixed/report.json"), "--output", str(output / "fixed/audit.json")]),
        ("compare", 0, ["compare", str(output / "faulty/report.json"), str(output / "fixed/report.json"),
                        "--output", str(output / "comparison")]),
    ]
    checks = {}
    for name, code, command in expected:
        with redirect_stdout(io.StringIO()):
            observed = cli(command)
        checks[name] = observed == code
        if not checks[name]:
            raise ValueError("Standalone client acceptance failed at " + name)
    faulty = json.loads((output / "faulty/report.json").read_text())
    fixed = json.loads((output / "fixed/report.json").read_text())
    replay = json.loads((output / "faulty/replay.json").read_text())
    artifacts = sorted([*output.glob("faulty/*.json"), *output.glob("faulty/*.jsonl"),
                        *output.glob("fixed/*.json"), *output.glob("fixed/*.jsonl"), output / "comparison/comparison.json"])
    result = {"schema_version": 1, "kind": "standalone-harness-validation", "passed": all(checks.values()),
              "platform": faulty["platform"], "target": faulty["target"], "checks": checks,
              "relocated_sdk": True, "compiled_checkout_sources": False,
              "scope": "Project-authored client using the existing registry profile; not external user adoption or full LoLa",
              "runner_names": list(names), "runner_sha256": binaries, "sdk_manifest_sha256": hashlib.sha256(
                  (sdk / "share/interleave-harness/harness-manifest.json").read_bytes()).hexdigest(),
              "faulty_first_failure_bound": faulty["failure"]["bound"],
              "faulty_first_failure_trial": faulty["failure"]["trial_number"],
              "fixed_complete_bounds": [level["preemption_bound"] for level in fixed["levels"] if level["status"] == "complete"],
              "fixed_trials": fixed["total_trials"], "reproduction_rate": replay["reproduction_rate"],
              "artifacts_sha256": {p.relative_to(output).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in artifacts}}
    (output / "harness-validation.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-dir", type=Path, default=ROOT / "build")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--target", help="Configured SSH alias for QNX 8")
    parser.add_argument("--remote-dir", default="/tmp/interleave-harness-client")
    parser.add_argument("--sdk-root", type=Path)
    parser.add_argument("--jobs", type=int, choices=range(1, 17), default=1)
    parser.add_argument("--binary-prefix", default="interleave-process", help="Build and select these named standalone executables")
    args = parser.parse_args()
    result = validate(args)
    print(json.dumps({key: value for key, value in result.items() if key != "artifacts_sha256"}, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit("Standalone harness validation incomplete: " + type(error).__name__) from None
