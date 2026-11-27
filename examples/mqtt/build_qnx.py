#!/usr/bin/env python3
"""Build QNX's unchanged broker in an isolated output directory, one job."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"tools"))
from fetch_mosquitto import fetch


def build(output, sdk_root=None):
    source,manifest,count=fetch()
    options=["-DWITH_TLS=OFF","-DWITH_CJSON=OFF","-DDOCUMENTATION=OFF",
             "-DWITH_APPS=OFF","-DWITH_PLUGINS=OFF","-DWITH_CLIENTS=OFF",
             "-DCMAKE_BUILD_TYPE=Release","-DCMAKE_C_FLAGS_RELEASE=-O1 -DNDEBUG"]
    # This is a loopback-only component test. It does not install a broker into
    # the SDK or host, or recommend a production transport configuration.
    configure=["cmake","-S",str(source),"-B",str(output),*options]
    if sdk_root is not None:
        environment=sdk_root/"qnxsdp-env.sh"
        if not environment.is_file():
            raise ValueError("The explicit SDK root lacks qnxsdp-env.sh")
        configure += ["-DCMAKE_TOOLCHAIN_FILE="+str(ROOT/"cmake/qnx-x86_64.cmake"),"-DCMAKE_C_FLAGS=-D_QNX_SOURCE"]
    def execute(command):
        if sdk_root is not None:
            command=["bash","-c",'set -e; . "$1" >/dev/null; shift; exec "$@"',"interleave-mqtt",str(environment),*command]
        subprocess.run(command,check=True,cwd=ROOT)
    execute(configure)
    execute(["cmake","--build",str(output),"--target","mosquitto","--parallel","1"])
    binary=output/"src/mosquitto"
    receipt=dict(schema_version=1,source=manifest,unmodified_source_files=count,
                 target="qnx-x86_64" if sdk_root else "host",options=options,
                 binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
                 native_execution="not_checked",scope="Unmodified upstream broker, minimal loopback test build. No source patch or SDK installation.")
    (output/"broker-build.json").write_text(json.dumps(receipt,indent=2)+"\n")
    return receipt


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--sdk-root",type=Path,help="Omit for a host build; supply a licensed SDP 8 root for QNX")
    args=parser.parse_args()
    print(json.dumps(build(args.output.resolve(),args.sdk_root.resolve() if args.sdk_root else None)))
