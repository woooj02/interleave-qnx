#!/usr/bin/env python3
"""Fetch only pinned, hashed source and license files; execute no upstream scripts."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Verify the cache without networking")
    args = parser.parse_args()
    manifest = json.loads((ROOT / "benchmarks/score/manifest.json").read_text())
    if manifest["repository"] != "eclipse-score/communication":
        raise ValueError("Unexpected upstream repository")
    for entry in manifest["files"]:
        path = Path(entry["path"])
        if path.is_absolute() or ".." in path.parts or entry["variant"] not in {"before", "after"}:
            raise ValueError("Invalid source destination")
        if not re.fullmatch(r"[0-9a-f]{40}", entry["commit"]):
            raise ValueError("Invalid pinned revision")
        target = ROOT / ".cache/score" / entry["variant"] / path
        if target.exists():
            data = target.read_bytes()
        elif args.check:
            raise ValueError("Pinned source cache missing; run without --check to populate it")
        else:
            url = f"https://raw.githubusercontent.com/{manifest['repository']}/{entry['commit']}/{entry['path']}"
            request = urllib.request.Request(url, headers={"User-Agent": "interleave-source-bootstrap"})
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read(1_000_001)
            if len(data) > 1_000_000:
                raise ValueError("Unexpected source size")
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError(f"Source hash mismatch: {entry['variant']}/{entry['path']}")
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    print(f"Verified {len(manifest['files'])} pinned upstream source/license files")


if __name__ == "__main__":
    main()

