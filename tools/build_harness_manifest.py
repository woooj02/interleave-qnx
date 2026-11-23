#!/usr/bin/env python3
"""Record the source and support files shipped with the native harness."""
import hashlib
import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
names = ["CMakeLists.txt", "LICENSE", "native/process/runner.cpp", "native/process/digest.hpp",
         "native/process/protocol.hpp", "native/process/state.hpp", "native/process/harness.hpp",
         "native/process/sampling.hpp",
         "native/process/coid_observer.hpp",
         "cmake/InterleaveHarnessConfig.cmake.in", "cmake/InterleaveApplication.cmake",
         "cmake/application_main.cpp.in", "cmake/qnx-x86_64.cmake",
         "tools/application_metadata.py", "tools/build_harness_manifest.py"]
data = {"schema_version": 1, "api_version": 1,
        "files": {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in names},
        "json_dependency": json.loads((root / "third_party/json.json").read_text())}
target = Path(sys.argv[1])
target.parent.mkdir(parents=True, exist_ok=True)
text = json.dumps(data, indent=2, sort_keys=True) + "\n"
if not target.exists() or target.read_text() != text:
    target.write_text(text)
