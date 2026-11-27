# Interleave

Interleave uses QNX message passing to pause workers and check a repair against
every ordering in a declared bounded search.

A service can restart successfully, pass every process-health check, and still
forward old data as fresh. Interleave finds an ordering that breaks the declared
contract and keeps that order as a replayable regression test. A completed
search reports the scope it exhausted; sampling reports the executions observed.

## Try it

Requires Linux, Python 3.10+, CMake, a C++17 compiler, and network access for
pinned dependencies. From this repository:

```sh
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -e .
interleave quickstart --output runs/first-run
```

This builds the example with one compiler job, finds the failures, replays them
20 times, checks both repairs, and opens the review. These are **Linux process
results**. The review shows the platform and uses recorded data; its controls
step through the saved execution.

For **QNX 8 x86_64 in QEMU**, first install a licensed QNX SDP 8 and QEMU
([setup instructions](docs/engineering-guide.md#qnx-8-target-setup)), then run:

```sh
interleave quickstart --native --output runs/first-qnx
```

The native command cross-builds with q++ `gcc_ntox86_64`, boots one private
one-vCPU guest, deploys the binaries, runs acceptance, and opens the review. It
stops its guest on completion or failure. Use `--sdk-root /path/to/sdk` for an
SDK outside `.cache/qnx800`, or `--no-open` for a terminal-only run. Each run
needs a fresh output directory. Build and run diagnostics stay in that directory.
The SDK build wrapper preserves an existing CMake configuration. New builds use
Release; select another explicitly with `python tools/build_qnx.py --build-type Debug`.

## What to look for

Start with **The failure**: the consumer accepted sample #9 as fresh, but only
samples after #11 count as fresh in that recorded session. Process health stays
green. Follow **Find the order → Reduce → Reproduce → Verify the repair**.
The actual sample numbers come from the selected execution.

The switch bound is a limit on forced changes of worker. `k=1` permits one
switch away from a worker that could continue. A completed or blocked worker
can yield without using that budget.

## Verified native cases

| Case | Failure | Replay | Repaired bounded search |
| --- | --- | --- | --- |
| Gateway readiness/cursor race | Normal order passes; first failure at k=1 | 20/20 | 45 trials, k=0–2 clean |
| Pinned S-CORE rollback registry | Normal order passes; first failure at k=1 | 20/20 | 22 trials, k=0–2 clean |
| Optional stale QNX connection-death notification | Normal order passes; first failure at k=1 | 20/20 | 14 trials, k=0–2 clean |

The gateway is a report-inspired faulty example. S-CORE is a reduced component
regression against a published failure and repair, using unchanged upstream
synchronization files. These are not new bug discoveries.

The native execution uses `MsgSend`/`MsgReceive`/`MsgReply`, full-width `rcvid_t`,
separate processes, retained shared memory, and real process replacement.
[Requirements and verification matrix](docs/requirements.md) identify the
verified implementation. The automated native quickstart remains **under native
acceptance**, separate from the results above.

## Try your own test

The optional mutex adapter accepts a separately built QNX pthread/C++ executable.
Create its campaign without writing a custom Interleave profile:

```sh
interleave init --program my-test --workers 2 --failure-exit 42 --output campaigns/my-test.json
```

Compile your test normally, stage its binary, then search and replay it with
`interleave`. [The application guide](docs/synchronization-adapter.md)
shows the commands and supported execution policy. Exit-code assertions are
optional; mutex cycles are checked independently. Conditions, main/worker
interaction, and startup races are outside this adapter's current scope.
An ordinary reduced S-CORE component test has passed this path on QNX: normal
orders passed, search found the known failure on trial 5 at k=1, replay was
20/20, and the repair passed all eight trials through k=1. The upstream component
was unchanged; its ordinary exit-code assertions needed no custom profile.
Use `--progress` on `run` or `replay` to see preparation and completed attempts
while keeping the final JSON on stdout.
For explicit restart and application contracts, use the
[native harness interface](docs/native-harness.md).

For data behavior, [recovery contracts](docs/recovery-contracts.md) distinguish
fresh events, retained latest state and buffered replay using publisher and
receiver records. `interleave recovery-check` evaluates an ordinary observation
window without a custom checker. Uncertain publisher fences remain explicitly
inconclusive when the data cannot decide the result.
After quickstart has built the process examples, check a repair in one command:

```sh
interleave verify campaigns/gateway_faulty.yaml campaigns/gateway_fixed.yaml \
  --recovery-contract examples/recovery-contracts/fresh-samples.json --output runs/contract-check
```

This searches, reduces, replays 20 times, checks the candidate and creates
`runs/contract-check/review/index.html`. The offline workbench explains the
policy, failing handoff and candidate coverage. Stage logs and partial results
remain available if work stops. The policy and publisher workload must match;
changing the tested traffic cannot establish a repair. Individual `run`,
`replay`, `audit` and `compare` commands remain available. This optional path
has host process verification; its QNX execution is separate from the native
table above. It uses the gateway observation interface and requires an existing
build/target; it does not install an SDK or start a guest.

The [Mosquitto experiment](examples/mqtt/README.md) runs an unchanged broker
through restart and checks real client output. Retained delivery passes a
latest-state contract but violates a fresh-event requirement; changing the
receiver configuration then passes that same fresh-event contract. This is
documented MQTT behavior exposing an application-integration mismatch, not a
new broker bug. Its automated execution is Linux; QNX scheduling evidence is
listed separately above.

For another service, supply publisher/receiver windows and run
`interleave recovery-compare before.json candidate.json --contract contract.json --output runs/service-repair`.
It checks the same workload and subscription context and creates an offline
review. This establishes an **observed finite-window repair**, separate from
the bounded native scheduling results. The concurrent-reader broker experiment
checks retained state, event history and an unaffected subscription together;
its prepared failures must identify exactly the affected reader.

## Why QNX

QNX isolates services so a failed service can restart while the system keeps
running. Interleave checks whether the replacement handles surviving state
correctly. The scheduler runs locally on QNX; the host sends a whole trial,
with no network round trip for each checkpoint.

Systematic concurrency testing is established prior art, including
[CHESS](https://www.microsoft.com/en-us/research/publication/chess-a-systematic-testing-tool-for-concurrent-software/).
The contribution here is its QNX recovery workflow and replayable native
counterexample. In the current
[controlled-scheduler comparison](docs/scheduler-comparison.md), random sampling
found the included failures sooner. An uncontrolled stress comparison is still
needed; no superiority over stress testing is claimed.

## Reference

| QNX role | API | Source |
| --- | --- | --- |
| Pause and release workers | `MsgSend` / `MsgReceive` / `MsgReply` | [Checkpoint transport](native/qnx/checkpoint.c) |
| Retain state across replacement | `shm_open` / `mmap`, process restart | [Shared state](native/process/state.hpp), [runner](native/process/runner.cpp) |
| Check a live connection | `ConnectServerInfo` | [Kernel observer](native/process/coid_observer.hpp) |
| Confirm mutex waits | `devctl(DCMD_PROC_TIDSTATUS)` | [Optional adapter](native/mutex/runner.cpp) |

Run `python -m pip install -e . pytest`, then `python -m pytest -q` from a fresh
clone. The suite fetches pinned dependencies and builds its host examples with
one compiler job before testing. It does not install or launch QNX.

- [Execution limits and result meanings](LIMITS.md)
- [Detailed build, run, audit, and QNX setup guide](docs/engineering-guide.md)
- [Synchronization adapter](docs/synchronization-adapter.md)
- [QNX connection recovery](docs/coid-recovery.md)
- [Frozen requirements](docs/requirements.md)

Source and tests are MIT licensed. Third-party components keep their own
licenses. SDK contents, credentials, and raw run artifacts are excluded from Git.
