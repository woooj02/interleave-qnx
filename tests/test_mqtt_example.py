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


def test_queued_payloads_arriving_before_subscription_ack_are_not_discarded(monkeypatch):
    directory = Path(__file__).resolve().parents[1] / "examples/mqtt"
    monkeypatch.syspath_prepend(str(directory))
    spec = importlib.util.spec_from_file_location("event_example", directory / "event_recovery.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # A resumed durable session can deliver queued publications before the
    # client's redundant SUBSCRIBE is acknowledged. Preserve both portions.
    program = "print('{\"sequence\":9}'); print('SUBACK'); print('{\"sequence\":10}')"
    with module.child([sys.executable, "-c", program], terminal=True) as process:
        lines, rows = module.Lines(process), []
        module.consume(lines, rows, until=lambda line: line == "SUBACK")
        assert rows == [{"sequence": 9}]
        module.consume(lines, rows, count=2)
        assert rows == [{"sequence": 9}, {"sequence": 10}]
