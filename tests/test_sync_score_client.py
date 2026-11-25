"""Build the ordinary component regression without the Interleave SDK."""
from pathlib import Path
import subprocess


def test_independent_component_test_build_and_repaired_postconditions(tmp_path):
    root = Path(__file__).resolve().parents[1]
    subprocess.run(["cmake", "-S", str(root / "examples/mutex/score"), "-B", str(tmp_path)],
                   check=True, capture_output=True)
    subprocess.run(["cmake", "--build", str(tmp_path), "--parallel", "1"],
                   check=True, capture_output=True)
    # Uncontrolled runs of the faulty revision are not a necessity gate.
    assert (tmp_path / "rollback-test-before").is_file()
    repaired = subprocess.run([str(tmp_path / "rollback-test-after")],
                              check=True, capture_output=True, text=True, timeout=5)
    assert repaired.stdout.strip() == "preparations=1 remaining_logs=0"
