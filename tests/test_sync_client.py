"""Verify the standalone client builds with only the platform's pthread API."""
from pathlib import Path
import subprocess
import pytest


@pytest.fixture(scope="module")
def standalone(tmp_path_factory):
    executable = tmp_path_factory.mktemp("pthread-client")/"client"
    source = Path(__file__).resolve().parents[1]/"examples/mutex/standalone/client.c"
    subprocess.run(["cc", "-pthread", "-std=c11", str(source), "-o", str(executable)], check=True, capture_output=True)
    return executable


@pytest.mark.parametrize("mode", ["recursive", "try", "lifetime", "zero"])
def test_separately_built_client_modes(standalone, mode):
    result = subprocess.run([str(standalone), mode], capture_output=True, timeout=5)
    assert result.returncode == 0
