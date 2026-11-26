# Optional QNX synchronization adapter

This extension launches a separately built pthread executable, supplies a
child-only preload, and controls its mutex operations locally on QNX through
blocking `MsgSend`/`MsgReply`. The application does not include Interleave
headers, link an Interleave library, implement a profile, or supply a custom
oracle. The existing gateway, registry and connection-recovery harnesses remain
separate supported workflows.

The ordinary S-CORE component workflow has passed on QNX 8 x86_64: search,
reduction, 20 replays, repaired bounded search and comparison through the public
CLI. The supported execution policy and exclusions below define its scope.

## Build and stage

Use a licensed QNX SDP 8 x86_64 environment and the private guest described in
the main README. All guest deployments disappear when a disposable boot ends.

```sh
python tools/fetch_dependencies.py
python tools/fetch_spdlog.py
. .cache/qnx800/qnxsdp-env.sh
cmake -S extensions/mutex -B build-qnx-mutex -DCMAKE_TOOLCHAIN_FILE="$PWD/cmake/qnx-x86_64.cmake"
cmake --build build-qnx-mutex --parallel 1
python -m pip install -e .
export INTERLEAVE_SSH_CONFIG="$PWD/.cache/qnx-native/ssh/config"
interleave --build-dir build-qnx-mutex --target interleave-native --remote-dir /tmp/interleave deploy \
  --program mutex-abba-before --program mutex-abba-after \
  --program rotation-before --program rotation-after --license SPDLOG-LICENSE.MIT
```

Use the `remote_dir` returned by deployment for every command in that boot:

```sh
interleave --build-dir build-qnx-mutex --target interleave-native --remote-dir "$RELEASE" \
  run campaigns/mutex/abba_faulty.json --output runs/sync-abba-faulty --progress
interleave --build-dir build-qnx-mutex --target interleave-native --remote-dir "$RELEASE" \
  replay runs/sync-abba-faulty/witness.json --runs 20 --output runs/sync-abba-replay --progress
interleave audit runs/sync-abba-faulty/report.json
```

`run` exits 0 for a fully explored bounded clean result, 1 for a verified violation,
and 2 for an inconclusive or unverified result. `replay` exits 0 only when every
requested attempt reproduces the same failure predicate, otherwise 2. Reports,
the retained journal, the reduced witness and the stored-evidence audit have
distinct roles. A successful stored audit performs no new QNX execution.
Progress appears automatically in an interactive terminal. Use `--progress` to
retain it when output is redirected: preparation, completed search trials,
reduction checks and replay attempts go to stderr. The result on stdout remains
JSON. A completed trial is an execution outcome, not a completed coverage claim.

## Bring a separately built application

Compile your application with the QNX toolchain normally. Copy its executable
into the deployment build directory, stage it with `deploy --program NAME`, and
create a schema-2 JSON campaign like `campaigns/mutex/abba_faulty.json`. Declare
the exact number of pthread workers and the executable arguments. An argument
equal to `{trial_dir}` is replaced with an empty, private directory for that
trial. Source filenames and application names do not select native behavior.
The variant field is a comparison label; it does not assume an outcome.

The manifest sends a whole schedule to the coordinator. Network round trips
are not used to grant individual checkpoints. Worker start, completion and
operation acknowledgements are telemetry. Mutex requests are scheduling points.
Switches away from an actor blocked by observed ownership do not consume the
preemption budget; switches away from an enabled actor do. Completion continues
the previous enabled actor, otherwise the lowest actor ID.

## Contract and scope

Scheduling points include executable-code pthread calls and public libc++
`std::mutex` / `std::recursive_mutex` calls made by the executable. The C++
bridge forwards the original implementation and tags its native handle; it
does not infer ownership from the object's memory region. A counter checks
that each selected C++ API entry has a matching native operation request.
Missing forwarding is inconclusive. Caller scope is restored on exceptions.

Subsequent calls on an observed mutex stay controlled. Private runtime locks
run normally. The immutable ELF caller map is captured before workers start.
Unrecognized direct pthread library callers are rejected unless their mutex is
already observed. Public C++ API calls from unrecognized libraries are always
inconclusive. Link the component into the executable for this version. Application
condition waits remain unsupported behind C++ wrappers. Runtime-only wait
diagnostics name the calling module and offset in the saved diagnostics.

The contract rejects cyclic acquisition attempts on observed private mutexes.
An optional `expectation.failure_exits` list reuses an ordinary test's exit-code
assertions. Zero means successful completion. Only explicitly declared codes
from 1 through 125 are test failures; signals, instrumentation exits and other
codes remain inconclusive. A test-exit replay checks the same declared exit
predicate, not an inferred internal cause. Use distinct codes for distinct
assertions or select one existing unit test.
The native coordinator tracks actual successful acquisitions and releases. On
a cycle, diagnostic releases execute the pending operations against the kernel;
they are recorded separately from searched scheduling grants. The checker
distinguishes a kernel mutex wait cycle from QNX returning `EDEADLK` for
nonrecursive reentry. A rejected call is not described as a permanent hang.
Kernel inspection corroborates wait state and object identity; it does not
independently establish the ownership graph supplied by the operation trace.

The supported target is QNX 8 x86_64, with full-width `rcvid_t` handling and the
verified `pthread_mutex_t.__owner` wait identity. Workers must be created by the
main thread, all declared workers must start, and worker functions must return
normally. Worker function execution is held until the main thread reaches its
first join after creating all workers. Main is held at that boundary until the
worker phase completes. This supports quiescent setup, including C++ thread
construction, without treating its allocations as application concurrency.
It deliberately does not search startup races or main-thread interaction with
running workers. Tests that need worker progress before the first join are
outside this execution policy. Main-thread initialization, postconditions and
joining are outside the search.
Main synchronization while workers run, nested creation, worker joins, condition
waits, barriers, timed mutex waits, blocking rwlocks and semaphores are rejected
when intercepted. Timeouts, unsupported behavior, unexpected actual results,
inconsistent ownership, zero observed acquisitions and missing completion are
inconclusive. Worker process creation and explicit `pthread_exit` are also
outside this adapter's supported lifecycle.

Only intercepted pthread mutex operations are modeled. Hidden/static calls,
arbitrary I/O, signals, atomics and the rest of the OS are not systematically
controlled. This is not an arbitrary-binary sandbox or a real-time deadline
proof. Replay identity includes the application basename, application, preload and coordinator bytes,
worker count and arguments; it does not fingerprint every dynamic dependency.
The same-cycle predicate retains actor operation and owner-acquisition ordinals
and their cycle relation. It does not assign application semantics to heap
objects or preserve ASLR addresses across executions.

`target_seconds` measures the coordinator from trial construction through
evidence assembly, excluding final teardown and serialization. Host durations
also include transport and any cooling waits. These are measurements in the
declared QEMU/CPU-quota configuration, not production deadline guarantees.

The spdlog fixture uses unmodified pinned upstream headers and a message
timestamp beyond the next rotation; it never changes the system clock. It
reproduces the [known upstream rotation defect](https://github.com/gabime/spdlog/issues/1570)
and its [published repair](https://github.com/gabime/spdlog/commit/0b86d6a451ce74adcb79d72b567f40ea04b26092).
This optional defect can appear at zero preemptions. It does not demonstrate
that search was necessary, and it is not a new discovery. The original required
cases and the owned ABBA example retain their separate search-necessity gates.

## Ordinary component tests

`examples/mutex/score` is a separate CMake application that links the pinned
upstream rollback component and the platform thread library. It does not import
Interleave. The ID/assert adapters are the same dependency substitutions used by
the original reduced benchmark. Upstream synchronization files stay unchanged.
The caller follows each revision's API, including the repaired preparation flag
under the entry mutex. This is a reduced component regression, not a deployment
of the full S-CORE middleware.

```sh
cmake -S examples/mutex/score -B build-qnx-rollback-test -DCMAKE_TOOLCHAIN_FILE="$PWD/cmake/qnx-x86_64.cmake"
cmake --build build-qnx-rollback-test --parallel 1
cp build-qnx-rollback-test/rollback-test-before build-qnx-rollback-test/rollback-test-after build-qnx-mutex/
```

Stage those two applications with the same `deploy --program` interface, then
use `campaigns/mutex/rollback_faulty.json` and `rollback_fixed.json`. Exit 42
means logs remain after rollback; exit 44 means the preparation count differs
from one. Exit 43 is an unexpected execution error and remains inconclusive.
This rechecks a published failure and its repair; it is not a new discovery.

Verified native result for this reduced component test:

| Check | Observation |
| --- | --- |
| Normal order | Both k=0 trials passed |
| Search | First failure on trial 5, k=1; exit 42, one rollback log remains |
| Coverage of the normal execution | Two application mutexes, eight C++ mutex operations |
| Reduction | Eight forced ordering choices reduced to two; eight executed grants retained |
| Replay | Same declared exit predicate in 20/20 fresh attempts |
| Repair | All eight trials through k=1 completed successfully |

Integration declares two workers and failure exits 42/44 in the JSON campaign.
The reduced test driver supplies those ordinary assertions; the upstream
synchronization source is unchanged. It supplies no Interleave checkpoint,
state schema, callback or custom checker. This is technical integration evidence,
not evidence of outside adoption or full-middleware coverage.

Run both campaigns with the same deployment, replay the witness, and compare
the reports. The faulty run's exit 1 is the expected counterexample result:

```sh
interleave --build-dir build-qnx-mutex --target interleave-native --remote-dir "$RELEASE" \
  run campaigns/mutex/rollback_faulty.json --output runs/rollback-faulty --progress
interleave --build-dir build-qnx-mutex --target interleave-native --remote-dir "$RELEASE" \
  replay runs/rollback-faulty/witness.json --runs 20 --output runs/rollback-replay --progress
interleave --build-dir build-qnx-mutex --target interleave-native --remote-dir "$RELEASE" \
  run campaigns/mutex/rollback_fixed.json --output runs/rollback-fixed --progress
interleave compare runs/rollback-faulty/report.json runs/rollback-fixed/report.json \
  --output runs/rollback-comparison
```

The comparison exits 0 only for a compatible failing baseline and completed
bounded-clean candidate. Open `comparison.html` to follow the readable before
and after reports. It compares saved executions and performs no additional
target testing.

For an uncontrolled baseline, launch the same component-test executable without
the preload: `rollback-test-before --repeat 10000`. Every iteration creates fresh
component state and two ordinary OS-scheduled workers. The result counts both
test predicates, execution errors and the first nonzero trial. Run the repaired
executable with the same count. This is a reduced component stress workload,
not the gateway benchmark or a production-load measurement. A sampled run with
zero failures does not establish bounded coverage.
