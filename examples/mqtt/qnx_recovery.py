#!/usr/bin/env python3
"""Run the unchanged QNX broker through the same finite recovery experiments.

Uses an existing private SSH target. The caller owns guest startup and shutdown.
Official host MQTT clients reach only the broker's guest-loopback listener.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import secrets
import shlex
import socket
import subprocess
import sys
import time
import re

from interleave.artifacts import prepare_empty_directory
from interleave.process_backend import ssh_command

from recovery import exercise as retained_experiment
from event_recovery import exercise as event_experiment
from multi_recovery import exercise as multi_experiment

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"tools"))
from fetch_mosquitto import fetch


def ssh_options(command,*options):
    separator=command.index("--")
    return [arg for arg in command[:separator] if arg!="-T"]+list(options)+command[separator:]


class QNXBroker:
    def __init__(self,target,binary):
        self.ssh=ssh_command(target)
        self.binary=binary.resolve()
        receipt=json.loads((binary.parent.parent/"broker-build.json").read_text())
        if receipt.get("target")!="qnx-x86_64":
            raise ValueError("Use a broker cross-built with the QNX SDK, not a host executable")
        self.sha256=hashlib.sha256(self.binary.read_bytes()).hexdigest()
        if self.sha256!=receipt["binary_sha256"]:
            raise ValueError("Broker bytes differ from the build receipt")
        self.release="/tmp/interleave-mqtt/release-"+self.sha256[:20]
        self.workspaces={}

    def run(self,command,*,data=None,check=True):
        text=shlex.join(command) if isinstance(command,list) else command
        return subprocess.run([*self.ssh,text],input=data,capture_output=True,check=check,timeout=90)

    def upload(self,path,data,executable=False):
        result=self.run(["cat",path],check=False)
        if result.returncode==0:
            if result.stdout!=data:
                raise ValueError("Existing staged broker dependency differs; preserved")
        else:
            self.run("cat > "+shlex.quote(path),data=data)
        if executable:
            self.run(["chmod","700",path])

    def __enter__(self):
        identity=self.run(["uname","-s","-r","-m"]).stdout.decode().strip().split()
        if len(identity)!=3 or identity[0]!="QNX" or not identity[1].startswith("8."):
            raise ValueError("This experiment requires a real QNX 8 target")
        self.account=self.run(["id","-un"]).stdout.decode().strip()
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}",self.account) is None:
            raise ValueError("Unsupported test account name")
        self.run(["mkdir","-p",self.release])
        self.upload(self.release+"/mosquitto",self.binary.read_bytes(),True)
        source,manifest,_=fetch(check=True)
        for name in manifest["license_files"]:
            self.upload(self.release+"/"+name,(source/name).read_bytes())
        version=self.run([self.release+"/mosquitto","-h"]).stdout.decode().splitlines()[0]
        if not version.startswith("mosquitto version 2.0.15"):
            raise ValueError("Unexpected staged upstream broker version")
        self.source=dict(kind="independent-service-experiment",system="QNX",driver_system="Linux",
                         target=dict(system=identity[0],release=identity[1],architecture=identity[2]),
                         broker=version,broker_sha256=self.sha256,upstream_revision=manifest["revision"],
                         scope="Unmodified QNX-maintained broker on actual QNX; official host clients through private SSH forwarding. Finite graceful-restart observations, not systematic broker schedule coverage or a new defect.")
        return self

    def __exit__(self,*error):
        for path in self.workspaces.values():
            # Every path is generated here beneath our versioned release.
            self.run(["rm","-rf",path],check=False)

    @contextmanager
    def running(self,root,config,port):
        remote=self.workspaces.get(root)
        if remote is None:
            remote=self.release+"/work-"+secrets.token_hex(10)
            self.run(["mkdir","-m","700",remote])
            self.workspaces[root]=remote
        # The broker reads only the generated test config. No existing target
        # service, database, user configuration or system listener is changed.
        config_data=config.read_text().replace(str(root),remote)+"user "+self.account+"\n"
        self.run("cat > "+shlex.quote(remote+"/mosquitto.conf"),data=config_data.encode())
        forward=ssh_options(self.ssh,"-o","ExitOnForwardFailure=yes","-N","-L",f"127.0.0.1:{port}:127.0.0.1:{port}")
        tunnel=subprocess.Popen(forward,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        process=None
        try:
            broker=shlex.join([self.release+"/mosquitto","-c",remote+"/mosquitto.conf","-p",str(port)])
            # A private remote terminal keeps shutdown tied to this foreground
            # job. Ctrl-C invokes Mosquitto's graceful SIGINT handler without
            # looking up or signalling a remembered target PID.
            process=subprocess.Popen([*ssh_options(self.ssh,"-tt"),"exec "+broker],
                                     stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,bufsize=0)
            deadline=time.monotonic()+30
            while True:
                if tunnel.poll() is not None:
                    raise RuntimeError("The private broker forward did not start")
                try:
                    with socket.create_connection(("127.0.0.1",port),timeout=.5):
                        break
                except OSError:
                    if time.monotonic()>=deadline:
                        raise RuntimeError("The private broker forward did not become ready")
                    time.sleep(.05)
            yield process
        finally:
            try:
                if process is not None:
                    try:
                        process.communicate(input=b"\x03",timeout=90)
                    except (BrokenPipeError,subprocess.TimeoutExpired):
                        process.kill();process.communicate(timeout=10)
                        raise RuntimeError("Native broker terminal did not complete its owned shutdown")
                    if process.returncode:
                        raise RuntimeError("Native broker did not stop successfully")
                    persisted=self.run(["cat",remote+"/mosquitto.db"],check=False)
                    if persisted.returncode==0:
                        if len(persisted.stdout)>16*1024*1024:
                            raise ValueError("Unexpected broker persistence size")
                        (root/"mosquitto.db").write_bytes(persisted.stdout)
            finally:
                tunnel.terminate()
                try:
                    tunnel.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    tunnel.kill();tunnel.wait(timeout=10)
                tunnel.stderr.close()


def exercise(output,target,binary):
    prepare_empty_directory(output)
    with QNXBroker(target,binary) as runtime:
        retained=retained_experiment(output/"retained",runtime=runtime)
        events=event_experiment(output/"events",runtime=runtime)
        readers=multi_experiment(output/"readers",runtime=runtime)
    summary=dict(schema_version=1,platform="qnx",source=runtime.source,
                 retained=retained,events=events,readers=readers,passed=True,
                 scope="Actual native broker execution with finite contracts. No model, inferred native execution, new defect or bounded schedule claim.")
    (output/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    return summary


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target",required=True)
    parser.add_argument("--binary",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(exercise(args.output,args.target,args.binary),indent=2))
