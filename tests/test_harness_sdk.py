import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from interleave.cli import main
from interleave.engine import Campaign
from interleave.process_backend import ProcessBackend

ROOT = Path(__file__).resolve().parents[1]
RUNNERS = ("registry-check-before", "registry-check-after")


def execute(command, **options):
    return subprocess.run(command, check=True, capture_output=True, text=True, timeout=60, **options)


@pytest.fixture(scope="module")
def standalone(tmp_path_factory):
    root = tmp_path_factory.mktemp("standalone-harness")
    original = root / "original sdk"
    execute(["cmake", "--install", str(ROOT / "build"), "--prefix", str(original)])
    # Relocation must work, with neither source nor build directories in the
    # consumer's include paths. The installed archive owns the coordinator.
    prefix = root / "relocated sdk"
    original.rename(prefix)
    client = root / "separate client"
    shutil.copytree(ROOT / "examples/registry-client", client, ignore=shutil.ignore_patterns("upstream", "build*", "__pycache__"))
    shutil.copytree(ROOT / ".cache/score", client / "upstream")
    build = root / "client build"
    execute(["cmake", "-S", str(client), "-B", str(build), "-DCMAKE_PREFIX_PATH=" + str(prefix),
             "-DINTERLEAVE_CLIENT_BINARY_PREFIX=registry-check"])
    execute(["cmake", "--build", str(build), "--parallel", "2"])
    return client, build, prefix


def test_installed_coordinator_supports_a_separately_built_component_and_ci(standalone, tmp_path, capsys):
    client, build, prefix = standalone
    output = tmp_path / "records"
    assert not (build / "interleave-process-before").exists()
    assert all((build / name).is_file() for name in RUNNERS)
    # Reproduce the former adoption barrier without falling back to an unrelated
    # checkout binary. Explicit selection must preserve all evidence checks.
    assert main(["--build-dir", str(build), "run", str(ROOT / "campaigns/registry_faulty.yaml"),
                 "--output", str(tmp_path / "without-selection")]) == 2
    assert "Process runner missing" in capsys.readouterr().err
    common = ["--build-dir", str(build), "--runners", *RUNNERS]
    assert main(common + ["run", str(ROOT / "campaigns/registry_faulty.yaml"), "--output", str(output / "faulty")]) == 1
    capsys.readouterr()
    assert main(common + ["replay", str(output / "faulty/witness.json"), "--runs", "20"]) == 0
    assert json.loads(capsys.readouterr().out)["reproduction_rate"] == "20/20"
    assert main(common + ["run", str(ROOT / "campaigns/registry_fixed.yaml"), "--output", str(output / "fixed")]) == 0
    capsys.readouterr()
    assert main(["audit", str(output / "faulty/report.json")]) == 0
    capsys.readouterr()
    assert main(["compare", str(output / "faulty/report.json"), str(output / "fixed/report.json")]) == 0
    assert json.loads(capsys.readouterr().out)["repair_confirmed_within_bounds"]
    report = json.loads((output / "faulty/report.json").read_text())
    assert report["failure"]["bound"] == 1 and report["levels"][0]["status"] == "complete"
    app = report["source_manifest"]["application"]
    assert app["name"] == "standalone-registry-client"
    assert app["files"]["registry.cpp"] == hashlib.sha256((client / "registry.cpp").read_bytes()).hexdigest()
    assert not any(name.startswith("/") for name in app["files"])
    assert str(ROOT) not in json.dumps(report["source_manifest"])
    assert report["source_manifest"]["harness"]["api_version"] == 1
    for cmake in prefix.rglob("*.cmake"):
        assert str(ROOT) not in cmake.read_text()


def test_client_cannot_silently_run_an_undeclared_profile(standalone):
    _, build, _ = standalone
    with ProcessBackend(build, runners=RUNNERS) as backend:
        with pytest.raises(ValueError, match="contract profile"):
            backend.run(Campaign("gateway", "faulty"), 0, {})
        assert not backend.sessions


def test_named_client_still_requires_the_requested_comparison_role(standalone):
    _, build, _ = standalone
    with ProcessBackend(build, runners=tuple(reversed(RUNNERS))) as backend:
        with pytest.raises(ValueError, match="identity"):
            backend.run(Campaign("registry", "faulty"), 0, {})
        assert not backend.sessions


def test_client_provenance_rejects_inputs_outside_its_project(standalone, tmp_path):
    client, _, prefix = standalone
    helper = next(prefix.rglob("application_metadata.py"))
    manifest = next(prefix.rglob("harness-manifest.json"))
    output = tmp_path / "metadata.hpp"
    run = subprocess.run([sys.executable, str(helper), "--root", str(client), "--output", str(output),
        "--sdk-manifest", str(manifest), "--name", "test-client", "--variant", "faulty", "--profiles", "1",
        str(ROOT / "LICENSE")], capture_output=True, text=True)
    assert run.returncode != 0 and not output.exists()


def test_component_hash_mismatch_prevents_an_incremental_client_build(standalone):
    client, build, _ = standalone
    path = client / "upstream/before/score/mw/com/impl/bindings/lola/rollback_synchronization.cpp"
    original = path.read_bytes()
    try:
        path.write_bytes(original + b"\n// altered upstream\n")
        run = subprocess.run(["cmake", "--build", str(build), "--parallel", "2"], capture_output=True, text=True)
        assert run.returncode != 0 and "Source hash mismatch" in run.stderr
    finally:
        path.write_bytes(original)


def test_sdk_rejects_a_different_target_os(standalone, tmp_path):
    client, _, prefix = standalone
    run = subprocess.run(["cmake", "-S", str(client), "-B", str(tmp_path / "different-target"),
        "-DCMAKE_SYSTEM_NAME=Generic", "-DCMAKE_PREFIX_PATH=" + str(prefix)], capture_output=True, text=True)
    assert run.returncode != 0 and "install a matching target SDK" in run.stderr
