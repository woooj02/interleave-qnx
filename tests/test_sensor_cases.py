"""Build the ordinary sensor-data tests without the Interleave SDK and check their declared campaigns."""
from pathlib import Path
import json
import subprocess

import pytest

from interleave.sync import SyncCampaign

ROOT = Path(__file__).resolve().parents[1]
CASES = {"replay": (3, (42, 44)), "torn": (2, (42,)), "fusion": (2, (42,))}


@pytest.fixture(scope="module")
def build(tmp_path_factory):
    directory = tmp_path_factory.mktemp("sensor")
    subprocess.run(["cmake", "-S", str(ROOT / "examples/sensor"), "-B", str(directory)], check=True, capture_output=True)
    subprocess.run(["cmake", "--build", str(directory), "--parallel", "1"], check=True, capture_output=True)
    return directory


@pytest.mark.parametrize("case", sorted(CASES))
def test_repaired_revision_passes_ordinary_runs(build, case):
    # Uncontrolled runs of the faulty revision are not a necessity gate.
    assert (build / f"sensor-{case}-before").is_file()
    sampled = subprocess.run([str(build / f"sensor-{case}-after"), "--repeat", "200"],
                             check=True, capture_output=True, text=True, timeout=20)
    outcome = json.loads(sampled.stdout)
    assert outcome["test"] == f"sensor-{case}" and outcome["method"] == "ordinary-os-scheduling"
    assert outcome["runs"] == 200 and outcome["violations"] == outcome["execution_errors"] == 0


@pytest.mark.parametrize("case", sorted(CASES))
def test_campaigns_declare_the_test_assertions(case):
    workers, exits = CASES[case]
    for side, variant in (("before", "faulty"), ("after", "fixed")):
        campaign = SyncCampaign.from_dict(json.loads((ROOT / f"campaigns/sensor/{case}_{variant}.json").read_text()))
        assert campaign.program == f"sensor-{case}-{side}" and campaign.variant == variant
        assert campaign.workers == workers and campaign.failure_exits == exits


def test_sensor_sources_do_not_import_interleave():
    for source in (ROOT / "examples/sensor").glob("*.?pp"):
        includes = [line for line in source.read_text().splitlines() if line.startswith("#include")]
        assert includes and not any("interleave" in line.lower() for line in includes), source.name
    assert "interleave" not in (ROOT / "examples/sensor/CMakeLists.txt").read_text().lower().replace("do not include or link interleave", "")


def test_bad_arguments_are_rejected(build):
    for arguments in (["--repeat"], ["--repeat", "0"], ["--repeat", "x"], ["--other", "3"]):
        assert subprocess.run([str(build / "sensor-torn-after"), *arguments], capture_output=True).returncode == 64
