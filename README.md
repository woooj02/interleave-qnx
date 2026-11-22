# Interleave

Checkpoint-guided recovery-order testing for QNX 8 applications.

Interleave explores execution orders that ordinary startup and restart tests can
miss, checks the resulting data or recovery state, and saves a replayable witness.
The first cases are a gateway activation race and a reduced S-CORE rollback
benchmark. [Requirements](docs/requirements.md) define the complete target scope.

## Current implementation

The host foundation runs **compiled C++ scenarios**, not a Python-only simulation
of their algorithms. A Python runner explores checkpoint choices with iterative
preemption bounds, checks a separate publisher ledger, reduces replay constraints,
and writes a self-contained HTML timeline report.

| Component | Status |
| --- | --- |
| Host checkpoint scheduler and bounded search | Implemented and tested |
| Gateway activation defect and atomic initialization repair | Threaded host fixture |
| S-CORE before/after registry comparison | Unmodified pinned registry source, reduced host harness |
| Witness replay, constraint reduction, HTML report | Implemented and tested on host |
| QNX MsgSend/MsgReply probe and toolchain file | Source prepared; native build/run not yet verified |
| QNX separate-process pipeline, local coordinator, and SSH transport | Pending |

The host gateway fixture begins at reattachment after a **modeled** restart.
It does not kill/restart processes or use target shared memory. Its watermark
is captured during warm-up; concurrent native handshake edge cases remain to
be exercised. Host passes do not satisfy native acceptance requirements.

## Host quick start

Requires Linux, Python 3.10+, a C++17 compiler, CMake, and network access for the
small pinned upstream source bootstrap. A QNX SDK is not needed for this stage.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e . pytest
python tools/fetch_score.py
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel 2
python -m pytest -q
interleave run campaigns/gateway_faulty.yaml --output runs/gateway-faulty
```

A discovered failure exits **1**, a complete clean search exits **0**, and an
inconclusive run or invalid input exits **2**. Failure is expected for the faulty
campaign. Open `runs/gateway-faulty/report.html` to inspect its timeline.

```sh
interleave replay runs/gateway-faulty/witness.json
interleave run campaigns/gateway_fixed.yaml --output runs/gateway-fixed
interleave compare runs/gateway-faulty/report.json runs/gateway-fixed/report.json
interleave run campaigns/registry_faulty.yaml --output runs/registry-faulty
interleave run campaigns/registry_fixed.yaml --output runs/registry-fixed
```

Successful witness reproduction exits 0. Each search completes lower bounds
before advancing; a budget-limited lower bound cannot establish the search gate.
Reports state actual valid orders and bounds without inventing a total count.
Constraint reduction may retain the same executed grant count; both are shown.

## Native checkpoint milestone

After installing and sourcing a licensed QNX SDP 8 environment, configure:

```sh
cmake -S . -B build-qnx -DCMAKE_TOOLCHAIN_FILE=cmake/qnx-x86_64.cmake
cmake --build build-qnx
```

The current native target is `interleave-checkpoint-probe`. Run it on QNX 8
x86_64 under QEMU and retain its JSON output with the exact toolchain and OS
versions. This probe controls two same-process actor threads through actual
`MsgSend`/`MsgReply`, retains `rcvid_t`, and has bounded control waits. It is not
yet the separate-process pipeline or native search runner. The toolchain and
probe are unverified until this target build/run is performed.

## Development and publication

Original code is MIT licensed, copyright Aryan Neopane. The S-CORE registry keeps
its Apache-2.0 source/license provenance; see [the benchmark notes](benchmarks/score/README.md).
The fetched source cache, SDK, environments, builds, and raw run outputs are
ignored. No private target addresses, credentials, or personal paths belong in
tracked files. Enable the staged-content check in a local checkout:

```sh
git config core.hooksPath .githooks
python tools/check_publication.py
```

The publication check detects common accidental leaks; review source and history
before changing repository visibility. Never commit SDK binaries or credentials.

