#!/usr/bin/env python3
"""Verify QNX's pinned public Mosquitto source without modifying cached files."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def fetch(check=False):
    manifest = json.loads((ROOT/"third_party/mosquitto.json").read_text())
    revision = manifest["revision"]
    if (manifest["repository"] != "https://github.com/qnx-ports/mosquitto" or
            len(revision) != 40 or any(c not in "0123456789abcdef" for c in revision)):
        raise ValueError("Unexpected upstream identity")
    cache = ROOT/".cache/mosquitto"
    archive_path = cache/"source.tar.gz"
    if not archive_path.is_file():
        if check:
            raise ValueError("Mosquitto cache missing; run tools/fetch_mosquitto.py")
        with urllib.request.urlopen("https://codeload.github.com/qnx-ports/mosquitto/tar.gz/"+revision, timeout=60) as response:
            data = response.read(20_000_001)
        if len(data)>20_000_000 or hashlib.sha256(data).hexdigest()!=manifest["archive_sha256"]:
            raise ValueError("Upstream archive integrity mismatch")
        cache.mkdir(parents=True, exist_ok=True)
        with archive_path.open("xb") as stream:
            stream.write(data)
    data = archive_path.read_bytes()
    if len(data)>20_000_000 or hashlib.sha256(data).hexdigest()!=manifest["archive_sha256"]:
        raise ValueError("Cached archive differs; it was preserved")
    destination, expected, links = cache/revision, {}, {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for member in archive:
            parts = PurePosixPath(member.name).parts
            if len(parts)<2 or member.isdir():
                continue
            relative = PurePosixPath(*parts[1:])
            # The pinned documentation link stays within this source tree.
            if member.issym() and str(relative)=="www/man" and member.linkname=="../man":
                links[str(relative)]=member.linkname
                continue
            if (relative.is_absolute() or ".." in relative.parts or not member.isfile() or
                    member.size>4_000_000 or str(relative) in expected or len(expected)>=10000):
                raise ValueError("Unexpected upstream archive member")
            expected[str(relative)] = archive.extractfile(member).read(4_000_001)
    if not expected or sum(map(len,expected.values()))>64_000_000:
        raise ValueError("Unexpected upstream source size")
    for name, value in expected.items():
        path = destination/name
        for parent in path.parents:
            if parent==cache:
                break
            if parent.is_symlink():
                raise ValueError("Cached source directory is a symbolic link")
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.read_bytes()!=value)):
            raise ValueError("Cached upstream source differs; it was preserved")
        if not path.exists():
            if check:
                raise ValueError("Cached upstream source is incomplete")
            path.parent.mkdir(parents=True,exist_ok=True)
            with path.open("xb") as stream:
                stream.write(value)
    for name,target in links.items():
        path=destination/name
        if path.is_symlink():
            if str(path.readlink())!=target:
                raise ValueError("Cached documentation link differs")
        elif path.exists() or check:
            raise ValueError("Cached documentation link missing or changed")
        else:
            path.symlink_to(target,target_is_directory=True)
    actual = {str(p.relative_to(destination)) for p in destination.rglob("*") if p.is_file() or p.is_symlink()}
    if actual != set(expected)|set(links):
        raise ValueError("Unexpected cached source file; cache was preserved")
    return destination, manifest, len(expected)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check",action="store_true")
    source,manifest,count=fetch(parser.parse_args().check)
    print(json.dumps(dict(repository=manifest["repository"],revision=manifest["revision"],unmodified_files=count)))
