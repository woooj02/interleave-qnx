#!/usr/bin/env python3
"""Recover actual queued MQTT events, then check logical-subscription continuity.

Uses an unchanged broker and official clients on loopback. These are finite
configuration experiments, not new middleware defects or native QNX execution.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import tempfile

from interleave.artifacts import prepare_empty_directory
from interleave.cli import main as interleave
from recovery import Lines, child


def consume(lines, rows, *, until=None, count=None):
    """Keep payloads that arrive before SUBACK as well as after registration."""
    while count is None or len(rows) < count:
        line = lines.until(lambda _: True)
        if line.startswith("{"):
            rows.append(json.loads(line))
        if until and until(line):
            return


def capture(executables, source, *, durable, runtime=None):
    publications, recovered = [], []
    with tempfile.TemporaryDirectory(prefix="interleave-events-") as directory:
        root = Path(directory)
        config = root / "mosquitto.conf"
        config.write_text(f"persistence true\npersistence_location {root}/\nautosave_interval 0\n")
        client_config = root / "client-config"
        client_config.mkdir()
        environment = dict(os.environ, XDG_CONFIG_HOME=str(client_config))
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        broker = [executables["mosquitto"], "-c", str(config), "-p", str(port)]
        def running():
            return runtime.running(root,config,port) if runtime else child(broker)
        common = ["-h", "127.0.0.1", "-p", str(port), "-t", "interleave/events", "-q", "1"]

        def publish(sequence, retained=False):
            row = dict(stream="samples", source_instance=7, sequence=sequence, value=sequence * 10)
            subprocess.run([executables["mosquitto_pub"], *common, *(["-r"] if retained else []), "-m", json.dumps(row)],
                           check=True, capture_output=True, timeout=5, env=environment)
            publications.append(row)

        def ready(process):
            Lines(process).until(lambda line: "mosquitto version " in line and line.endswith(" running"))

        with running() as process:
            ready(process)
            publish(8, retained=True)
            # Establish the durable subscription at publisher cut 8. The initial
            # retained read verifies the application's resume cursor, outside
            # the recovery window being assessed below.
            with child([executables["mosquitto_sub"], *common, "-c", "-i", "event-reader", "-d", "-C", "1", "-W", "10"],
                       env=environment, terminal=True) as initial:
                bootstrap = []
                consume(Lines(initial), bootstrap, count=1)
                if initial.wait(timeout=5) != 0 or [r["sequence"] for r in bootstrap] != [8]:
                    raise RuntimeError("Initial reader did not acknowledge cursor 8")
            # The disconnected subscriber's broker-side queue must preserve
            # these non-retained events; retained state alone cannot do so.
            for sequence in (9, 10, 11):
                publish(sequence)
        if not (root / "mosquitto.db").is_file():
            raise RuntimeError("The owned broker did not persist its session state")

        with running() as process:
            ready(process)
            arguments = [executables["mosquitto_sub"], *common, "-i", "event-reader", "-R", "-d",
                         "-C", "4" if durable else "1", "-W", "10"]
            if durable:
                arguments.append("-c")
            with child(arguments, env=environment, terminal=True) as reader:
                lines = Lines(reader)
                consume(lines, recovered, until=lambda line: "received SUBACK" in line)
                if durable:
                    consume(lines, recovered, count=3)
                publish(12)
                consume(lines, recovered, count=4 if durable else 1)
                if reader.wait(timeout=5) != 0:
                    raise RuntimeError("Recovered receiver did not finish its finite observation window")

    # Keeping -c preserves the original logical subscription and cut. Without
    # it, reconnect replaces that subscription at the publisher's current cut.
    cut = 8 if durable else 11
    return dict(schema_version=1, kind="recovery-observation",
                publisher=dict(complete=True, publications=publications, sessions=[
                    dict(stream="samples", consumer="reader", session=1 if durable else 2,
                         source_instance=7, watermark=cut)]),
                consumer=dict(complete=True, deliveries=[dict(**row, consumer="reader", session=1 if durable else 2) for row in recovered]),
                provenance=dict(**source, preserved_subscription=durable,
                                initial_cursor_read=bootstrap[0], queued_while_disconnected=[9, 10, 11],
                                scope="Logical subscription established at cut 8; initial retained cursor read excluded from assessed recovery deliveries. Graceful broker restart, then finite receiver completion."))


def exercise(output, *, runtime=None):
    executables = {name: shutil.which(name) for name in ("mosquitto", "mosquitto_pub", "mosquitto_sub")}
    required=("mosquitto_pub", "mosquitto_sub") if runtime else executables
    if not all(executables[name] for name in required):
        raise ValueError("Install Mosquitto 2.x and its official clients first")
    version = runtime.source["broker"] if runtime else subprocess.run([executables["mosquitto"], "-h"], text=True, capture_output=True, timeout=5).stdout.splitlines()[0]
    if not version.startswith("mosquitto version 2."):
        raise ValueError("This experiment requires Mosquitto 2.x")
    prepare_empty_directory(output)
    source = runtime.source if runtime else dict(kind="independent-durable-service-experiment", system=platform.system(), broker=version,
                  broker_sha256=hashlib.sha256(Path(executables["mosquitto"]).read_bytes()).hexdigest())
    observations = {}
    for name, durable in (("reference", True), ("reset", False), ("repaired", True)):
        observations[name] = capture(executables, source, durable=durable, runtime=runtime)
        (output / f"{name}.json").write_text(json.dumps(observations[name], indent=2)+"\n")
    contracts = {}
    for name, semantics, isolated in (("history", "buffered-events", False), ("fresh", "fresh-events", False),
                                      ("continuity", "fresh-events", True)):
        flow = dict(stream="samples", consumer="reader", semantics=semantics,
                    delivery="at-least-once", ordering="in-order", isolated=isolated)
        if semantics == "buffered-events":
            flow["resume_after"] = dict(source_instance=7, sequence=8)
        contracts[name] = dict(schema_version=1, kind="recovery-contract", flows=[flow])
        (output / f"{name}-contract.json").write_text(json.dumps(contracts[name], indent=2)+"\n")
    outcomes = {}
    for name, contract, reference, expected in (
            ("reset", "history", False, 1), ("repaired", "history", False, 0),
            ("reference", "fresh", False, 0), ("reset", "fresh", False, 0),
            ("reset", "continuity", True, 1), ("repaired", "continuity", True, 0)):
        label = f"{name}-{contract}"
        arguments = ["recovery-check", str(output / f"{name}.json"), "--contract", str(output / f"{contract}-contract.json"),
                     "--output", str(output / label)]
        if reference:
            arguments.extend(["--reference", str(output / "reference.json")])
        code = interleave(arguments)
        if code != expected:
            raise RuntimeError(f"Unexpected contract result for {label}: {code}")
        assessment = json.loads((output / label / "recovery.json").read_text())
        outcomes[label] = dict(status=assessment["status"], rules=sorted({v["rule"] for v in assessment["violations"]}))
    for name in ("history","continuity"):
        arguments=["recovery-compare",str(output/"reset.json"),str(output/"repaired.json"),
                   "--contract",str(output/f"{name}-contract.json"),"--output",str(output/f"repair-{name}")]
        if name=="continuity":arguments.extend(["--reference",str(output/"reference.json")])
        if interleave(arguments)!=0:
            raise RuntimeError("The public comparison did not establish the observed "+name+" repair")
    summary = dict(provenance=source,
                   versions={name:[row["sequence"] for row in value["consumer"]["deliveries"]] for name,value in observations.items()},
                   publisher_cuts={name:value["publisher"]["sessions"][0]["watermark"] for name,value in observations.items()},
                   outcomes=outcomes,
                   interpretation="Preserving the durable subscription recovers the queued events. Replacing it can pass its new local fresh-event contract while violating the separately declared requirement to preserve the original subscription. These are documented protocol choices, not a new broker defect or general delivery guarantee.")
    (output / "summary.json").write_text(json.dumps(summary, indent=2)+"\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    print(json.dumps(exercise(parser.parse_args().output), indent=2))
