# Standalone registry client

Copy this directory into a separate project. It builds against an installed
Interleave harness with `find_package`; it does not include or compile source
from the Interleave checkout. Its two caller threads exercise the same pinned
upstream S-CORE registry revisions as the built-in benchmark. This is an
integration example authored in this project, not an external user's adoption
or a newly discovered upstream bug. Full LoLa is outside the example's scope.

Install the harness from a completed host build:

```sh
cmake --install build --prefix /path/to/harness-sdk
```

Then, from this separate client directory:

```sh
python3 fetch_upstream.py
cmake -S . -B build -DCMAKE_PREFIX_PATH=/path/to/harness-sdk
cmake --build build --parallel 2
interleave --build-dir build run /path/to/interleave/campaigns/registry_faulty.yaml --output runs/faulty
interleave --build-dir build replay runs/faulty/witness.json --runs 20
interleave --build-dir build run /path/to/interleave/campaigns/registry_fixed.yaml --output runs/fixed
interleave audit runs/faulty/report.json
interleave compare runs/faulty/report.json runs/fixed/report.json --output runs/comparison
```

For QNX, install from `build-qnx` into a different prefix and configure the
client using the QNX x86_64 toolchain and that QNX prefix. Both client runners
use native MsgSend/MsgReply control. The host SDK cannot be linked into a QNX
client; the package rejects OS or architecture mismatches.

`upstream.json` pins original sources and Apache-2.0 LICENSE/NOTICE. The
bootstrap downloads only these eight verified files from upstream, and checks
them again before every build. Local adapters and caller code use the parent
project's MIT license. The generated manifest records client-relative source
hashes and the installed harness's provenance. A changed caller requires a new
binary and witness, without editing the host engine.
