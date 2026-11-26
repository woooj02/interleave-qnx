#!/usr/bin/env python3
"""Find a licensed SDK environment and cross-build without exposing its settings."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sdk-root", type=Path)
    parser.add_argument("--build-dir", type=Path, default=ROOT / "build-qnx")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--build-type", choices=["Debug", "Release", "RelWithDebInfo"],
                        help="Change build configuration explicitly; otherwise preserve an existing cache (new builds use Release)")
    args = parser.parse_args()
    if not 1 <= args.jobs <= 64:
        raise ValueError("Invalid build parallelism")
    environment_ready = ((Path(os.environ.get("QNX_HOST", "/nonexistent")) / "usr/bin/q++").is_file()
                         and (Path(os.environ.get("QNX_HOST", "/nonexistent")) / "usr/bin/qcc").is_file()
                         and Path(os.environ.get("QNX_TARGET", "/nonexistent")).is_dir())
    candidates = ([args.sdk_root / "qnxsdp-env.sh"] if args.sdk_root else
                  [ROOT / ".cache/qnx800/qnxsdp-env.sh", Path.home() / "qnx800/qnxsdp-env.sh",
                   Path("/opt/qnx800/qnxsdp-env.sh")])
    script = (None if environment_ready and not args.sdk_root else
              next((path for path in candidates if path.is_file()), None))
    if args.sdk_root and script is None:
        raise ValueError("The explicit SDK root does not contain qnxsdp-env.sh")
    if not environment_ready and script is None:
        print("QNX SDP 8 is not installed or sourced. Activate access at https://www.qnx.com/getqnx, "
              "then install the SDK with QNX Software Center.", file=sys.stderr)
        return 2
    def execute(command):
        if script is not None:
            command = ["bash", "-c", 'set -e; . "$1"; shift; exec "$@"', "interleave-sdk", str(script), *command]
        subprocess.run(command, check=True, cwd=ROOT)
    configure = ["cmake", "-S", str(ROOT), "-B", str(args.build_dir),
                 "-DCMAKE_TOOLCHAIN_FILE=" + str(ROOT / "cmake/qnx-x86_64.cmake")]
    if args.build_type or not (args.build_dir / "CMakeCache.txt").is_file():
        configure.append("-DCMAKE_BUILD_TYPE=" + (args.build_type or "Release"))
    execute(configure)
    execute(["cmake", "--build", str(args.build_dir), "--parallel", str(args.jobs)])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError):
        print("QNX cross-build incomplete; inspect the local compiler output.", file=sys.stderr)
        raise SystemExit(2)
