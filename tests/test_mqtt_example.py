"""The CLI registration barrier must be observable before receiver timeout."""
import importlib.util
from pathlib import Path
import sys


def test_registration_line_is_visible_before_a_terminal_client_exits():
    path = Path(__file__).resolve().parents[1] / "examples/mqtt/recovery.py"
    spec = importlib.util.spec_from_file_location("mqtt_example", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    command = [sys.executable, "-c", "import sys,time; print('READY',sys.stdout.isatty()); time.sleep(10)"]
    with module.child(command, terminal=True) as process:
        line = module.Lines(process).until(lambda line: line.startswith("READY"), seconds=3)
        assert line == "READY True"
        assert process.poll() is None
    assert process.poll() is not None
