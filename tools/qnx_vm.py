#!/usr/bin/env python3
"""Build and manage a private QNX 8 test guest using the licensed SDK."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
ALIAS = "interleave-native"


def library_definitions(sdk):
    """Fill the generic image templates from this SDK's actual ELF SONAMEs."""
    templates = sdk / "host/common/mkqnximage"
    macros = set()
    for directory in (templates / "inputs", templates / "snippets", templates / "opt_scripts"):
        for path in directory.iterdir():
            if path.is_file():
                macros.update(re.findall(r"__LIB[A-Z0-9_]+__", path.read_text(errors="replace")))
    definitions = []
    for macro in sorted(macros):
        stem = macro[2:-2].lower().replace("cplusplus", "c++")
        candidates = [sdk / "target/qnx/x86_64" / directory / (stem + ".so")
                      for directory in ("lib", "usr/lib")]
        library = next((path for path in candidates if path.is_file()), None)
        if library is None:
            # Some templates mention optional components not installed in SDP.
            continue
        result = subprocess.run(["readelf", "-d", str(library)], check=True, capture_output=True, text=True)
        match = re.search(r"\(SONAME\).*?\[([^\]]+)\]", result.stdout)
        if not match or not re.fullmatch(r"lib[A-Za-z0-9_+.-]+\.so\.[0-9.]+", match[1]):
            raise ValueError("Cannot determine a target library's ELF SONAME")
        definitions.extend(["#ifndef " + macro, "#define " + macro + " " + match[1], "#endif"])
    if not any(line.startswith("#define __LIBC__ ") for line in definitions):
        raise ValueError("The SDK has no usable x86_64 C runtime")
    return "\n".join(definitions) + "\n"


def qmp(state, command):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(5)
        connection.connect(str(state / "qmp.sock"))
        with connection.makefile("rb") as stream:
            if "QMP" not in json.loads(stream.readline()):
                raise ValueError("The local VM control socket did not identify QMP")
            for operation in ("qmp_capabilities", command):
                connection.sendall(json.dumps({"execute": operation}).encode() + b"\n")
                while True:
                    line = stream.readline()
                    if not line:
                        raise ValueError("The local VM closed its control connection")
                    response = json.loads(line)
                    if "error" in response:
                        raise ValueError("The local VM rejected the control command")
                    if "return" in response:
                        break
            return response["return"]


def status(state):
    try:
        return qmp(state, "query-status")
    except (OSError, ValueError):
        return None


def ssh_configuration(state, port):
    directory = state / "ssh"
    public = (state / "image/local/misc_files/ssh_host_ed25519_key.pub").read_text().split()
    if len(public) < 2 or public[0] != "ssh-ed25519":
        raise ValueError("The built image has no usable SSH host public key")
    known = directory / "known_hosts"
    known.write_text(f"[127.0.0.1]:{port} {public[0]} {public[1]}\n")
    config = directory / "config"
    config.write_text("\n".join([
        "Host " + ALIAS, "    HostName 127.0.0.1", f"    Port {port}", "    User root",
        "    IdentityFile " + json.dumps(str(directory / "id_ed25519")),
        "    IdentitiesOnly yes", "    StrictHostKeyChecking yes",
        "    UserKnownHostsFile " + json.dumps(str(known)),
        "    BatchMode yes", "    LogLevel ERROR", "",
    ]))
    return config


def start(sdk, state, cpus=1):
    if type(cpus) is not int or not 1 <= cpus <= 4:
        raise ValueError("Choose between one and four guest CPUs")
    current = status(state)
    if current is not None:
        return {"status": current.get("status", "running"), "ssh_alias": ALIAS, "native_acceptance": "not_checked"}
    if len(str(state / "qmp.sock").encode()) >= 104:
        raise ValueError("Choose a shorter --state-dir for the private Unix control socket")
    pidfile = state / "vm.pid"
    if pidfile.is_file():
        try:
            os.kill(int(pidfile.read_text().strip()), 0)
        except (ProcessLookupError, ValueError):
            pidfile.unlink()
        else:
            raise ValueError("An existing live PID record needs inspection; no image was changed or process signalled")
    qemu = ROOT / ".cache/tools/bin/qemu-system-x86_64"
    if not qemu.is_file():
        found = shutil.which("qemu-system-x86_64")
        if not found:
            raise ValueError("Install QEMU first with tools/install_qemu.py")
        qemu = Path(found)
    environment = sdk / "qnxsdp-env.sh"
    if not environment.is_file():
        raise ValueError("Install the licensed QNX SDP 8 first")
    state.mkdir(parents=True, exist_ok=True)
    state.chmod(0o700)
    directory = state / "ssh"
    directory.mkdir(exist_ok=True)
    directory.chmod(0o700)
    key = directory / "id_ed25519"
    if not key.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "interleave-local",
                        "-f", str(key)], check=True, capture_output=True)
    if not key.with_suffix(".pub").is_file():
        raise ValueError("The existing test identity has no public key; no key was overwritten")
    image = state / "image"
    image.mkdir(exist_ok=True)
    snippets = image / "local/snippets"
    snippets.mkdir(parents=True, exist_ok=True)
    definitions = library_definitions(sdk)
    generated = snippets / "definitions.interleave"
    if not generated.is_file() or generated.read_text() != definitions:
        generated.write_text(definitions)
    configuration = hashlib.sha256((definitions + key.with_suffix(".pub").read_text()
                                   + "compact-sdp8-v1").encode()).hexdigest()
    marker = state / "image-configuration.sha256"
    if (not (image / "output/ifs.bin").is_file() or not (image / "output/disk-qemu").is_file()
            or not marker.is_file() or marker.read_text().strip() != configuration):
        print("Building the QNX guest image…", file=sys.stderr, flush=True)
        command = ["bash", "-c", 'set -e; . "$1" >/dev/null; shift; exec "$@"', "interleave-sdk",
                   str(environment), "mkqnximage", "--noprompt", "--type=qemu", "--arch=x86_64",
                   "--hostname=interleave-target", "--cpu=2", "--ram=2G", "--proc=procnto-smp-instr",
                   "--sys-size=128", "--data-size=128", "--ssh-ident=" + str(key.with_suffix(".pub")), "--build"]
        with (state / "image-build.log").open("w") as log:
            result = subprocess.run(command, cwd=image, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode:
            raise RuntimeError("QNX image construction failed; inspect the private image-build.log locally")
        for filename in ("ifs.build", "system.build"):
            if re.search(r"__LIB[A-Z0-9_]+__", (image / "output/build" / filename).read_text()):
                raise ValueError("The generated image still contains unresolved library names")
        marker.write_text(configuration + "\n")
    if (state / "qmp.sock").exists():
        (state / "qmp.sock").unlink()
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    config = ssh_configuration(state, port)
    accelerator = "kvm" if os.access("/dev/kvm", os.R_OK | os.W_OK) else "tcg"
    command = [str(qemu), "-daemonize", "-pidfile", str(pidfile), "-display", "none", "-monitor", "none",
               "-qmp", "unix:" + str(state / "qmp.sock") + ",server=on,wait=off",
               "-serial", "file:" + str(state / "serial.log"),
               "-accel", accelerator + (",thread=multi" if accelerator == "tcg" else ""),
               "-cpu", "host" if accelerator == "kvm" else "max", "-smp", str(cpus), "-m", "2G",
               "-kernel", str(image / "output/ifs.bin"),
               # mkqnximage's disk-qemu is the flat disk behind its VMDK descriptor.
               # Use it directly: descriptor CID updates can damage descriptors
               # without a standalone CID field after repeated writable opens.
               # Each boot writes only to QEMU's disposable overlay. Deploy again
               # after a restart; an experiment must never mutate the base image.
               "-drive", "file=" + str(image / "output/disk-qemu") + ",if=ide,format=raw,snapshot=on",
               "-netdev", f"user,id=net0,restrict=on,hostfwd=tcp:127.0.0.1:{port}-:22",
               # Direct kernel boot needs no PXE ROM; this also works with a minimal QEMU install.
               "-device", "virtio-net-pci,netdev=net0,romfile=",
               "-object", "rng-random,filename=/dev/urandom,id=rng0", "-device", "virtio-rng-pci,rng=rng0",
               "-rtc", "base=utc,clock=host", "-no-reboot"]
    with (state / "qemu.log").open("w") as log:
        result = subprocess.run(command, cwd=state, stdout=log, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError("QEMU launch failed; inspect the private qemu.log locally")
    receipt = {"schema_version": 1, "accelerator": accelerator, "cpus": cpus, "ram_mib": 2048,
               "ssh_alias": ALIAS, "ssh_config": str(config), "kernel": "procnto-smp-instr",
               "image": "compact-sdp8", "disk_policy": "disposable-overlay-per-boot",
               "disk_format": "raw", "pid": int(pidfile.read_text().strip())}
    (state / "vm.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return {"status": "started", "accelerator": accelerator, "cpus": cpus, "ram_mib": 2048,
            "ssh_alias": ALIAS, "host_key_checking": "pinned", "network": "loopback-only SSH; guest egress restricted",
            "disk_policy": "disposable-overlay-per-boot", "native_acceptance": "not_checked"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "status", "stop"], nargs="?", default="start")
    parser.add_argument("--sdk-root", type=Path, default=ROOT / ".cache/qnx800")
    parser.add_argument("--state-dir", type=Path, default=ROOT / ".cache/qnx-native")
    parser.add_argument("--cpus", type=int, choices=range(1, 5), default=1,
                        help="Guest CPUs for a new VM (default: 1; an existing VM is unchanged)")
    args = parser.parse_args()
    os.umask(0o077)
    state = args.state_dir.expanduser().resolve()
    if args.action == "start":
        result = start(args.sdk_root.expanduser().resolve(), state, args.cpus)
    elif args.action == "status":
        current = status(state)
        result = {"status": current.get("status", "running") if current is not None else "not_running",
                  "native_acceptance": "not_checked"}
    elif status(state) is not None:
        qmp(state, "quit")
        deadline = time.monotonic() + 5
        while status(state) is not None and time.monotonic() < deadline:
            time.sleep(.1)
        result = {"status": "stopped" if status(state) is None else "stop_incomplete"}
    else:
        result = {"status": "not_running"}
    print(json.dumps(result))
    return 0 if result["status"] != "stop_incomplete" else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print("QNX VM setup incomplete: " + str(error), file=sys.stderr)
        raise SystemExit(2)
