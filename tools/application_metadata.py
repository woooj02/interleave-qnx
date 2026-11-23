#!/usr/bin/env python3
"""Fingerprint a client project without persisting local absolute paths."""
import argparse
import hashlib
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sdk-manifest", type=Path, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--variant", choices=["faulty", "fixed"], required=True)
    parser.add_argument("--profiles", type=int, choices=range(1, 8), required=True)
    parser.add_argument("files", type=Path, nargs="+")
    args = parser.parse_args()
    root = args.root.resolve()
    inputs = {}
    for path in args.files:
        path = path.resolve(strict=True)
        relative = path.relative_to(root).as_posix()
        inputs[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    sdk = json.loads(args.sdk_manifest.read_text())
    if sdk.get("api_version") != 1 or not sdk.get("files"):
        raise ValueError("Unsupported harness provenance")
    manifest = {"harness": sdk, "application": {"name": args.name, "variant": args.variant,
                "profiles": args.profiles, "files": inputs}}
    data = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
    header = "#pragma once\n#define INTERLEAVE_APPLICATION_MANIFEST " + json.dumps(data) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not args.output.exists() or args.output.read_text() != header:
        args.output.write_text(header)


if __name__ == "__main__":
    main()
