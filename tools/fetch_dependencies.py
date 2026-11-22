#!/usr/bin/env python3
"""Bootstrap pinned benchmark and JSON sources without executing upstream code."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    subprocess.run([sys.executable, str(ROOT / "tools/fetch_score.py")]
                   + (["--check"] if args.check else []), check=True)
    manifest = json.loads((ROOT / "third_party/json.json").read_text())
    if manifest["repository"] != "nlohmann/json" or not re.fullmatch(r"[0-9a-f]{40}", manifest["commit"]):
        raise ValueError("Unexpected JSON dependency identity")
    for entry in manifest["files"]:
        path = Path(entry["path"])
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Invalid dependency path")
        target = ROOT / ".cache/json" / path
        if target.exists():
            data = target.read_bytes()
        elif args.check:
            raise ValueError("Dependency cache missing; run tools/fetch_dependencies.py")
        else:
            request = urllib.request.Request(
                f"https://raw.githubusercontent.com/{manifest['repository']}/{manifest['commit']}/{path.as_posix()}",
                headers={"User-Agent": "interleave-source-bootstrap"})
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read(2_000_001)
        if len(data) > 2_000_000 or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError(f"Dependency integrity check failed: {path}")
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    print("Verified pinned JSON header and MIT license")


if __name__ == "__main__":
    main()
