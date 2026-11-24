# Native application integration

The installed `InterleaveHarness` CMake package lets a separate C++17 project
reuse Interleave's process coordinator, checkpoint transport, searched order,
cleanup and result protocol. Its application supplies worker behavior; the
Python engine, reduction, replay, audit and comparison commands remain the same.

The source interface supports three declared profiles: `registry` uses
two callers and the rollback-completion oracle; `gateway` uses the publisher,
gateway and consumer roles with the publisher-owned freshness ledger. The
QNX-only `coid` profile adds two connection-lifecycle actors and an independent
kernel-table/endpoint oracle; see the [connection profile](coid-recovery.md).
Application-enabled rules and state layout still belong to those profiles.
An unrelated device, contract or blocking primitive requires an explicit new
profile and its verification. Installing this SDK does not automatically
instrument an arbitrary program or make its OS schedule deterministic.

## Install and consume

Build the project normally, then install into an ordinary user-owned prefix:

```sh
cmake --install build --prefix /path/to/host-harness-sdk
```

Copy `examples/registry-client` into another project directory. Fetch its eight
hash-pinned upstream source/license files and build it against the prefix:

```sh
python3 fetch_upstream.py
cmake -S . -B build -DCMAKE_PREFIX_PATH=/path/to/host-harness-sdk
cmake --build build --parallel 1
```

That project's `CMakeLists.txt` uses:

```cmake
find_package(InterleaveHarness 0.1 CONFIG REQUIRED)
interleave_add_application(interleave-process-before
    NAME my-registry-client VARIANT faulty PROFILES registry
    SOURCES registry.cpp
    PROVENANCE_FILES component.hpp)
```

`VARIANT` names a comparison role, not an assumed outcome. A `fixed` candidate
can still fail; a `faulty` baseline can be clean. Build the repaired counterpart
as `interleave-process-after` with `VARIANT fixed`. That also defines
`INTERLEAVE_REPAIRED=1` for the application's source. Both executable names
form the default backend discovery convention. To retain an application's own
executable names, select the pair explicitly, faulty first and fixed second:

```sh
interleave --build-dir /path/to/client-build \
  --runners registry-check-before registry-check-after \
  run campaigns/registry_faulty.yaml --output runs/client-faulty
interleave --build-dir /path/to/client-build \
  --runners registry-check-before registry-check-after \
  replay runs/client-faulty/witness.json
```

The same pair applies to process `benchmark` and `compare-schedulers` commands.
For QNX, add the configured `--target` and versioned `--remote-dir`; the selected
basenames are resolved inside that directory. Application metadata still must
match the requested comparison role, QNX identity, profile and witness
fingerprint. Names do not bypass those checks. Each pair must contain distinct
basenames, with no paths or shell syntax. Static report commands, the threaded
backend and the bundled `deploy` command reject this option. Deploy a separate
application through its own workflow, or use the example validator below.

The package generates an entry point that calls the application's one function:

```cpp
void interleave_worker(const interleave::process::WorkerConfig& config,
                       interleave::process::SharedState& state);
```

For the registry profile, it must create two caller actors, use
`config.client(actor)` for each, put checkpoints outside application locks,
and report `state.preparations` and `state.remaining_logs` after joining them.
Each caller sends `Client::done()` before returning. The complete source is in
the standalone example; upstream registry files remain unmodified.

The gateway profile retains the explicit ring, session and acknowledgement
contract in `SharedState`. Its four worker roles and supported checkpoints are
illustrated by `native/process/default_application.cpp`. The consumer is an
observer; its internal instructions are not separately searched. Arbitrary
application blocking cannot be treated as checkpoint blocking. Unsupported
dependencies or expired deadlines must produce inconclusive execution.

## QNX build and verification

Use the licensed QNX SDP 8 environment and the completed `build-qnx` build to
install a second SDK prefix:

```sh
cmake --install build-qnx --prefix /path/to/qnx-harness-sdk
# In the separate client directory, with qnxsdp-env.sh sourced:
cmake -S . -B build-qnx \
  -DCMAKE_PREFIX_PATH=/path/to/qnx-harness-sdk \
  -DCMAKE_TOOLCHAIN_FILE=/path/to/qnx-harness-sdk/share/interleave-harness/qnx-x86_64.cmake
cmake --build build-qnx --parallel 1
```

The package rejects a different target OS or architecture. This is a versioned
C++17 source interface, API version 1, without a cross-version binary ABI
promise. Rebuild the library and client using compatible toolchains.

From the Interleave checkout, reproduce the full separate-project check:

```sh
python tools/validate_harness.py --output runs/harness-host
python tools/validate_harness.py --build-dir build-qnx \
  --target your-qnx-alias --output runs/harness-native
# Exercise a client with its own CMake target and executable names:
python tools/validate_harness.py --binary-prefix registry-check \
  --output runs/harness-named-client
```

Each command requires a new output directory and preserves its copied client,
relocated SDK, compiler commands, build log, search/reduction journals, witnesses,
20 fresh replays, audit receipts and repair comparison. The native command
deploys only this example and its licenses to a versioned private target path,
then checks both binaries' QNX identity and hashes before running. SSH uses the
same configured alias and optional `INTERLEAVE_SSH_CONFIG` as other commands.
The example's `INTERLEAVE_CLIENT_BINARY_PREFIX` CMake cache variable chooses its
executable prefix. The validator records the selected names and verifies both
deployed hashes before running the same discovery/replay/repair workflow.
The [runner-selection receipt](runner-validation.json) records a fresh named
consumer build in host CI and a separate actual QNX check using renamed,
byte-identical binaries from the retained installed-SDK client. The latter is
new target execution, without a fresh native compile. It also checks that
swapping comparison roles or requesting an undeclared profile still fails.

Observed Linux and QNX runs both find the known registry race first at k=1,
trial 5, replay it 20/20 and complete 22 repaired trials through k=2. These are
project-authored integration checks against an existing profile. They do not
measure another engineer's integration time, demonstrate external adoption,
execute full LoLa or establish a newly discovered upstream defect.

## Provenance and safety of the test boundary

All `SOURCES` and declared `PROVENANCE_FILES` must reside in the client project.
The generated manifest stores relative names and SHA-256 values plus the
installed harness manifest. It regenerates before each build. Header and other
non-source dependencies must be listed explicitly. It does not fingerprint
undeclared external dependencies or attest a supplied record's origin.

QNX actor threads wait in timed `MsgSend`; the coordinator holds full-width
`rcvid_t` handles and releases grants with `MsgReply`. Trial, actor incarnation,
checkpoint occurrence and sender PID remain checked by the shared coordinator.
A late reply or transport loss invalidates the trial. The application adapter
does not receive an API to bypass those checks. The SDK ships its MIT license
and the compiled JSON dependency's MIT notice; the example separately preserves
upstream Apache-2.0 LICENSE/NOTICE.
