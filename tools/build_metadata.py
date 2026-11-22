#!/usr/bin/env python3
"""Embed relative source paths and hashes, never host paths or environment data."""
import hashlib
import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
paths = [root / "CMakeLists.txt", root / "cmake/qnx-x86_64.cmake", root / "tools/build_metadata.py",
         root / "benchmarks/score/manifest.json", root / "third_party/json.json"]
paths += sorted((root / "native").rglob("*.hpp"))
paths += sorted((root / "native").rglob("*.cpp"))
paths += sorted((root / "native").rglob("*.h"))
paths += sorted((root / "native").rglob("*.c"))
paths += sorted((root / "benchmarks/score/adapters").rglob("*.h"))
paths += sorted((root / "benchmarks/score/adapters").rglob("*.hpp"))
manifest = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(set(paths))}
manifest["upstream"] = json.loads((root / "benchmarks/score/manifest.json").read_text())
manifest["json_dependency"] = json.loads((root / "third_party/json.json").read_text())
data = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
header = "#pragma once\n#define INTERLEAVE_SOURCE_MANIFEST " + json.dumps(data) + "\n"
target = Path(sys.argv[1])
target.parent.mkdir(parents=True, exist_ok=True)
if not target.exists() or target.read_text() != header:
    target.write_text(header)
