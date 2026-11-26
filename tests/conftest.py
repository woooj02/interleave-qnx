"""Prepare host examples for a fresh checkout; never install or launch QNX."""
import fcntl
from pathlib import Path
import subprocess
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session", autouse=True)
def host_examples():
    cache = ROOT / ".cache"
    cache.mkdir(exist_ok=True)
    with (cache / "host-tests.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with (cache / "host-test-build.log").open("w") as log:
            try:
                for command in [
                    [sys.executable, str(ROOT / "tools/fetch_dependencies.py")],
                    ["cmake", "-S", str(ROOT), "-B", str(ROOT / "build"), "-DCMAKE_BUILD_TYPE=Debug"],
                    ["cmake", "--build", str(ROOT / "build"), "--parallel", "1"],
                ]:
                    subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
            except (OSError, subprocess.SubprocessError):
                pytest.exit("Host examples could not be built. Install CMake and a C++17 compiler; inspect .cache/host-test-build.log.", returncode=2)
