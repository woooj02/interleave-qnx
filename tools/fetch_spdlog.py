#!/usr/bin/env python3
"""Verify pinned upstream headers; never execute upstream installation scripts."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    manifest = json.loads((ROOT/"third_party/spdlog.json").read_text())
    if manifest["repository"] != "https://github.com/gabime/spdlog" or manifest["license"] != "MIT":
        raise ValueError("Unexpected dependency identity")
    for role, revision in manifest["revisions"].items():
        if role not in {"before", "after"} or len(revision["commit"]) != 40 or any(c not in "0123456789abcdef" for c in revision["commit"]):
            raise ValueError("Invalid pinned revision")
        destination = ROOT/".cache/spdlog"/role
        expected = revision["files"]
        for name in expected:
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or not (name == "LICENSE" or name.startswith("include/spdlog/")):
                raise ValueError("Invalid dependency path")
        if not all((destination/name).is_file() for name in expected):
            if args.check:
                raise ValueError("spdlog cache missing; run tools/fetch_spdlog.py")
            url = "https://codeload.github.com/gabime/spdlog/tar.gz/" + revision["commit"]
            with urllib.request.urlopen(url, timeout=60) as response:
                data = response.read(20_000_001)
            if len(data) > 20_000_000 or hashlib.sha256(data).hexdigest() != revision["archive_sha256"]:
                raise ValueError("Upstream archive integrity mismatch")
            extracted = {}
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
                for member in archive:
                    parts = PurePosixPath(member.name).parts
                    if len(parts) < 2:
                        continue
                    relative = PurePosixPath(*parts[1:])
                    if relative.is_absolute() or ".." in relative.parts:
                        raise ValueError("Unsafe archive member")
                    name = str(relative)
                    if name not in expected:
                        continue
                    if not member.isfile() or member.size > 2_000_000 or name in extracted:
                        raise ValueError("Unexpected archive member")
                    value = archive.extractfile(member).read(2_000_001)
                    if hashlib.sha256(value).hexdigest() != expected[name]:
                        raise ValueError("Upstream file integrity mismatch")
                    extracted[name] = value
            if set(extracted) != set(expected):
                raise ValueError("Upstream archive is incomplete")
            for name, value in extracted.items():
                file = destination/name
                if file.exists() and file.read_bytes() != value:
                    raise ValueError("Existing dependency differs; it was preserved")
                file.parent.mkdir(parents=True, exist_ok=True)
                if not file.exists():
                    with file.open("xb") as stream:
                        stream.write(value)
        for name, digest in expected.items():
            if hashlib.sha256((destination/name).read_bytes()).hexdigest() != digest:
                raise ValueError("Cached upstream file changed")
        print(f"Verified {len(expected)} unmodified files for spdlog {role}")


if __name__ == "__main__":
    main()
