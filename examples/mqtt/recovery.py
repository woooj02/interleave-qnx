#!/usr/bin/env python3
"""Exercise an unchanged local Mosquitto broker through the public contract CLI.

Finite test workload, not a broker defect or a systematic schedule search.
All processes and persistent state are owned by this invocation.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import pty
import select
import shutil
import socket
import subprocess
import tempfile
import time

from interleave.artifacts import prepare_empty_directory
from interleave.cli import main as interleave


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
            raise RuntimeError("Owned MQTT process did not stop gracefully")


@contextmanager
def child(arguments, *, env=None, terminal=False):
    # Subscriber debug lines are block-buffered on a pipe. A private terminal
    # exposes SUBACK immediately, as in an interactive CLI, without timed sleeps.
    master, slave = pty.openpty() if terminal else (None, None)
    try:
        process = subprocess.Popen(arguments, stdout=slave if terminal else subprocess.PIPE,
                                   stderr=subprocess.STDOUT, bufsize=0, env=env)
    except BaseException:
        if terminal:
            os.close(master)
        raise
    finally:
        if terminal:
            os.close(slave)
    if terminal:
        process.stdout = os.fdopen(master, "rb", buffering=0)
    try:
        yield process
    finally:
        stop(process)
        process.stdout.close()


class Lines:
    def __init__(self, process):
        self.process, self.pending, self.recent = process, b"", []

    def until(self, accept, seconds=10):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if b"\n" in self.pending:
                line, self.pending = self.pending.split(b"\n", 1)
                text = line.decode("utf-8").rstrip("\r")
                self.recent = [*self.recent[-7:], text]
                if accept(text):
                    return text
                continue
            ready, _, _ = select.select([self.process.stdout], [], [], max(0, deadline-time.monotonic()))
            if ready:
                chunk = self.process.stdout.read(4096)
                if not chunk:
                    raise RuntimeError("Owned MQTT process exited before its expected observation: " + " | ".join(self.recent))
                self.pending += chunk
        raise RuntimeError("MQTT observation deadline expired")


def exercise(output, *, runtime=None):
    executables = {name: shutil.which(name) for name in ("mosquitto", "mosquitto_pub", "mosquitto_sub")}
    required=("mosquitto_pub", "mosquitto_sub") if runtime else executables
    if not all(executables[name] for name in required):
        raise ValueError("Install Mosquitto 2.x and its official command-line clients first")
    version = runtime.source["broker"] if runtime else subprocess.run([executables["mosquitto"], "-h"], text=True, capture_output=True, timeout=5).stdout.splitlines()[0]
    if not version.startswith("mosquitto version 2."):
        raise ValueError("This example requires Mosquitto 2.x (loopback-only -p listener)")
    prepare_empty_directory(output)
    source = runtime.source if runtime else dict(kind="independent-service-experiment", system=platform.system(), broker=version,
                  broker_sha256=hashlib.sha256(Path(executables["mosquitto"]).read_bytes()).hexdigest(),
                  scope="Unmodified broker, graceful restart, finite retained-value workload. No systematic scheduling or new broker defect is claimed.")
    with tempfile.TemporaryDirectory(prefix="interleave-mqtt-") as directory:
        root = Path(directory)
        # No listener directive: Mosquitto 2.x -p binds only the loopback interface.
        config = root / "mosquitto.conf"
        config.write_text(f"persistence true\npersistence_location {root}/\nautosave_interval 0\n")
        client_config = root / "client-config"
        client_config.mkdir()
        client_environment = dict(os.environ, XDG_CONFIG_HOME=str(client_config))
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        broker = [executables["mosquitto"], "-c", str(config), "-p", str(port)]
        def running():
            return runtime.running(root,config,port) if runtime else child(broker)
        common = ["-h", "127.0.0.1", "-p", str(port), "-t", "interleave/recovery", "-q", "1"]
        publications = []

        def publish(sequence):
            row = dict(stream="samples", source_instance=7, sequence=sequence, value=sequence * 10)
            subprocess.run([executables["mosquitto_pub"], *common, "-r", "-m", json.dumps(row)],
                           check=True, capture_output=True, timeout=5, env=client_environment)
            publications.append(row)  # PUBACK/client success establishes commit before the next action.

        def ready(process):
            Lines(process).until(lambda line: "mosquitto version " in line and line.endswith(" running"))
            if process.poll() is not None:
                raise RuntimeError("Owned broker failed during startup")

        with running() as process:
            ready(process)
            for sequence in (9, 10, 11):
                publish(sequence)
        if not (root / "mosquitto.db").is_file():
            raise RuntimeError("Graceful broker stop did not persist the workload")

        with running() as process:
            ready(process)
            # Debug SUBACK is a registration barrier, not an arbitrary startup sleep.
            with child([executables["mosquitto_sub"], *common, "-d", "-C", "2", "-W", "10"], env=client_environment, terminal=True) as retained, \
                 child([executables["mosquitto_sub"], *common, "-d", "-R", "-C", "1", "-W", "10"], env=client_environment, terminal=True) as fresh:
                retained_lines, fresh_lines = Lines(retained), Lines(fresh)
                retained_lines.until(lambda line: "received SUBACK" in line)
                fresh_lines.until(lambda line: "received SUBACK" in line)
                old = json.loads(retained_lines.until(lambda line: line.startswith("{")))
                if old["sequence"] != 11:
                    raise RuntimeError("Expected the last retained value from the restarted broker")
                publish(12)
                new = json.loads(retained_lines.until(lambda line: line.startswith("{")))
                filtered = json.loads(fresh_lines.until(lambda line: line.startswith("{")))
                if retained.wait(timeout=5) != 0 or fresh.wait(timeout=5) != 0:
                    raise RuntimeError("MQTT receiver did not finish its declared finite window")

    def observation(rows, mode):
        return dict(schema_version=1, kind="recovery-observation",
                    publisher=dict(complete=True, publications=publications, sessions=[
                        dict(stream="samples", consumer="reader", session=1, source_instance=7, watermark=11)]),
                    consumer=dict(complete=True, deliveries=[dict(**row, consumer="reader", session=1) for row in rows]),
                    provenance=dict(**source, receiver_mode=mode))

    histories = {"retained": observation([old, new], "default retained delivery"),
                 "fresh": observation([filtered], "mosquitto_sub -R excludes retained delivery")}
    for name, data in histories.items():
        (output / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n")
    outcomes = {}
    for name, mode, expected in (("state", "latest-state", 0), ("live-events", "fresh-events", 1),
                                 ("event-history", "buffered-events", 1), ("configured-live-events", "fresh-events", 0)):
        flow = dict(stream="samples", consumer="reader", semantics=mode)
        if mode != "latest-state":
            flow.update(delivery="exactly-once", ordering="in-order")
        if mode == "buffered-events":
            flow["resume_after"] = dict(source_instance=7, sequence=8)
        contract = output / f"{name}-contract.json"
        contract.write_text(json.dumps(dict(schema_version=1, kind="recovery-contract", flows=[flow]), indent=2)+"\n")
        history = output / ("fresh.json" if name == "configured-live-events" else "retained.json")
        code = interleave(["recovery-check", str(history), "--contract", str(contract), "--output", str(output / name)])
        if code != expected:
            raise RuntimeError(f"Unexpected public contract verdict for {name}: {code}")
        outcomes[name] = json.loads((output / name / "recovery.json").read_text())["status"]
    repair_code = interleave(["recovery-compare", str(output/"retained.json"), str(output/"fresh.json"),
                             "--contract", str(output/"live-events-contract.json"), "--output", str(output/"repair")])
    if repair_code != 0:
        raise RuntimeError("The public finite-window comparison did not establish the observed receiver repair")
    summary = dict(provenance=source, observed_retained_versions=[old["sequence"], new["sequence"]],
                   observed_configured_event_versions=[filtered["sequence"]], outcomes=outcomes,
                   repair_comparison="repair/recovery-comparison.json",
                   interpretation="The broker behaves as documented. Contract failures identify unsuitable application assumptions, not a Mosquitto defect. -R is a client choice that fits this finite fresh-event experiment, not a general exactly-once guarantee.")
    (output / "summary.json").write_text(json.dumps(summary, indent=2)+"\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    print(json.dumps(exercise(parser.parse_args().output), indent=2))
