#!/usr/bin/env python3
"""Check three concurrent reader promises on an unchanged MQTT broker.

Prepared configuration cases, not new broker defects or detection-rate estimates.
All protocol traffic, processes and persistence files belong to this invocation.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import tempfile
import time

from interleave.artifacts import prepare_empty_directory
from interleave.cli import main as interleave
from recovery import Lines, child
from event_recovery import consume


def capture(executables,source,*,events_durable,audit_durable,runtime=None):
    started=time.monotonic()
    with tempfile.TemporaryDirectory(prefix="interleave-readers-") as directory:
        root=Path(directory)
        config=root/"mosquitto.conf"
        config.write_text(f"persistence true\npersistence_location {root}/\nautosave_interval 0\n")
        clients=root/"clients";clients.mkdir()
        environment=dict(os.environ,XDG_CONFIG_HOME=str(clients))
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1",0));port=reservation.getsockname()[1]
        common=["-h","127.0.0.1","-p",str(port),"-t","interleave/readers","-q","1"]
        publications=[]
        broker=[executables["mosquitto"],"-c",str(config),"-p",str(port)]
        def running():
            return runtime.running(root,config,port) if runtime else child(broker)
        def ready(process):
            Lines(process).until(lambda line:"mosquitto version " in line and line.endswith(" running"))
        def publish(sequence):
            row=dict(stream="samples",source_instance=7,sequence=sequence,value=sequence*10)
            subprocess.run([executables["mosquitto_pub"],*common,"-r","-m",json.dumps(row)],
                           check=True,capture_output=True,env=environment,timeout=10)
            publications.append(row)
        with running() as process:
            ready(process);publish(8)
            for name in ("events","audit"):
                with child([executables["mosquitto_sub"],*common,"-c","-i","reader-"+name,"-d","-C","1","-W","20"],
                           terminal=True,env=environment) as reader:
                    initial=[];consume(Lines(reader),initial,count=1)
                    if reader.wait(timeout=10)!=0 or [r["sequence"] for r in initial]!=[8]:
                        raise RuntimeError("Reader did not establish its initial cursor")
            for sequence in (9,10,11):publish(sequence)
        if not (root/"mosquitto.db").is_file():
            raise RuntimeError("The owned broker did not persist the three-reader workload")
        specs=[("gauge",False,2), ("events",events_durable,4 if events_durable else 1),
               ("audit",audit_durable,4 if audit_durable else 1)]
        histories={name:[] for name,_,_ in specs}
        with running() as process, ExitStack() as stack:
            ready(process);readers={}
            for name,durable,count in specs:
                arguments=[executables["mosquitto_sub"],*common,"-i","reader-"+name,"-d","-C",str(count),"-W","20"]
                if name!="gauge":arguments.append("-R")
                if durable:arguments.append("-c")
                reader=stack.enter_context(child(arguments,terminal=True,env=environment))
                lines=Lines(reader);readers[name]=(reader,lines,count)
                consume(lines,histories[name],until=lambda line:"received SUBACK" in line)
            # All subscriptions are acknowledged while the publisher is
            # quiescent. Queued records preceding SUBACK stay in the capture.
            for name,(reader,lines,count) in readers.items():
                consume(lines,histories[name],count=count-1)
            publish(12)
            for name,(reader,lines,count) in readers.items():
                consume(lines,histories[name],count=count)
                if reader.wait(timeout=10)!=0 or histories[name][-1]["sequence"]!=12:
                    raise RuntimeError("A reader did not complete its declared finite window")
    sessions=[];deliveries=[]
    for name,durable,_ in specs:
        sessions.append(dict(stream="samples",consumer=name,session=1 if durable else 2,source_instance=7,
                             watermark=8 if durable else 11))
        deliveries.extend(dict(**row,consumer=name,session=1 if durable else 2) for row in histories[name])
    return dict(schema_version=1,kind="recovery-observation",
                publisher=dict(complete=True,publications=publications,sessions=sessions),
                consumer=dict(complete=True,deliveries=deliveries),
                provenance=dict(**source,protocol_checks=dict(publisher_acknowledged=True,subscriptions_acknowledged=True,
                                readers_completed=True),elapsed_seconds=time.monotonic()-started,
                                reader_configuration=dict(events_durable=events_durable,audit_durable=audit_durable)))


def exercise(output,*,runtime=None):
    executables={name:shutil.which(name) for name in ("mosquitto","mosquitto_pub","mosquitto_sub")}
    required=("mosquitto_pub","mosquitto_sub") if runtime else executables
    if not all(executables[name] for name in required):
        raise ValueError("Install Mosquitto 2.x and its official clients first")
    version=runtime.source["broker"] if runtime else subprocess.run([executables["mosquitto"],"-h"],capture_output=True,text=True,timeout=5).stdout.splitlines()[0]
    if not version.startswith("mosquitto version 2."):
        raise ValueError("This experiment requires Mosquitto 2.x")
    source=runtime.source if runtime else dict(kind="concurrent-reader-service-experiment",system=platform.system(),broker=version,
                 broker_sha256=hashlib.sha256(Path(executables["mosquitto"]).read_bytes()).hexdigest(),
                 scope="Three concurrent readers, documented subscription choices, finite graceful-restart workload. No new broker defect, fault causality, production deadline or systematic schedule coverage.")
    prepare_empty_directory(output)
    flows=[dict(stream="samples",consumer="gauge",semantics="latest-state"),
           dict(stream="samples",consumer="events",semantics="buffered-events",delivery="at-least-once",ordering="in-order",resume_after=dict(source_instance=7,sequence=8)),
           dict(stream="samples",consumer="audit",semantics="buffered-events",delivery="at-least-once",ordering="in-order",resume_after=dict(source_instance=7,sequence=8),isolated=True)]
    contract=dict(schema_version=1,kind="recovery-contract",flows=flows)
    contract_path=output/"contract.json";contract_path.write_text(json.dumps(contract,indent=2)+"\n")
    reference=output/"reference.json"
    cases={}
    for name,events_durable,audit_durable,expected in (("reference",True,True,0),("events-reset",False,True,1),
                                                      ("collateral-reset",True,False,1),("repaired",True,True,0)):
        observation=capture(executables,source,events_durable=events_durable,audit_durable=audit_durable,runtime=runtime)
        path=output/(name+".json");path.write_text(json.dumps(observation,indent=2)+"\n")
        code=interleave(["recovery-check",str(path),"--contract",str(contract_path),"--reference",str(reference),"--output",str(output/name)])
        if code!=expected:
            raise RuntimeError("Unexpected three-reader contract outcome for "+name)
        assessment=json.loads((output/name/"recovery.json").read_text())
        affected={row["consumer"] for row in assessment["violations"]}
        expected_affected={"events"} if name=="events-reset" else {"audit"} if name=="collateral-reset" else set()
        if affected!=expected_affected:
            raise RuntimeError("The assessment did not isolate the prepared reader failure")
        cases[name]=dict(protocol_checks=observation["provenance"]["protocol_checks"],status=assessment["status"],
                         deliveries={reader:[r["sequence"] for r in observation["consumer"]["deliveries"] if r["consumer"]==reader] for reader in ("gauge","events","audit")},
                         violations=[dict(consumer=r["consumer"],rule=r["rule"]) for r in assessment["violations"]],
                         elapsed_seconds=observation["provenance"]["elapsed_seconds"])
    for name in ("events-reset","collateral-reset"):
        if interleave(["recovery-compare",str(output/(name+".json")),str(output/"repaired.json"),
                       "--contract",str(contract_path),"--reference",str(reference),"--output",str(output/("repair-"+name))])!=0:
            raise RuntimeError("The public three-reader repair comparison did not pass")
    summary=dict(schema_version=1,provenance=source,cases=cases,
                 interpretation="Protocol completion stays successful in these prepared cases. Contracts distinguish valid retained state, lost event history and a changed supposedly unaffected subscription. These case outcomes are not a general effectiveness rate or measured engineering-time savings.")
    (output/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    return summary


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--output",type=Path,required=True)
    print(json.dumps(exercise(parser.parse_args().output),indent=2))
