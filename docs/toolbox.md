# More Interleave workflows

Start with the repository's `interleave quickstart` command. It builds the
example, finds and reduces failures, measures replay, checks repairs and opens
the offline review. The workflows here support deeper integration and analysis.

## Run on QNX 8

Install licensed QNX SDP 8 and QEMU using the
[setup guide](engineering-guide.md#qnx-8-target-setup), then run:

```sh
interleave quickstart --native --output runs/first-qnx
```

This cross-builds with q++ `gcc_ntox86_64`, starts a private one-vCPU QEMU guest,
deploys the binaries, runs acceptance and opens the review. It stops its guest
on completion or failure. Use `--no-open` for terminal-only execution or
`--sdk-root /path/to/sdk` for another SDK location. Each output directory must
be fresh. Diagnostics remain in `quickstart.log`.

The build wrapper preserves an existing CMake build configuration. New builds
use Release; select another explicitly with
`python tools/build_qnx.py --build-type Debug`.

The public native command passed at runtime revision `34908af`: both required
faults passed their normal-order gates, reproduced 20/20, and their repairs
completed the declared searches. This used an explicitly selected Debug build,
a cached build directory, QNX 8 x86_64 under QEMU/KVM and one guest vCPU. The
5% host-core task quota and one cooling pause made the run take about 11 minutes.
This is functional acceptance, not a default-Release timing measurement. Exact
source pins and historical cases remain in the [requirements matrix](requirements.md).

## Bring an application

| Task | Workflow |
| --- | --- |
| Search a separately built QNX pthread/C++ test | [Synchronization adapter](synchronization-adapter.md): `init`, `deploy`, `run`, `replay`, `compare` |
| Reuse the process coordinator in a separate C++ project | [Native harness](native-harness.md) |
| Declare fresh events, retained state or buffered history | [Recovery contracts](recovery-contracts.md) |
| Search, replay and compare under a declared gateway data contract | [One-command contract verification](recovery-contracts.md#search-and-verify-a-repair-with-a-declared-policy): `verify` |
| Compare ordinary service observations with matching traffic and context | [Finite-window repair comparison](recovery-contracts.md#check-a-repair-in-another-service): `recovery-compare` |
| Check an unchanged broker and several reader promises | [Mosquitto experiments](../examples/mqtt/README.md) |
| Inspect a QNX connection-lifecycle error | [Connection recovery](coid-recovery.md) |
| Compare controlled scheduling policies | [Measured scheduler study](scheduler-comparison.md) |

The mutex adapter supports a defined worker-mutex phase. Conditions, startup
races and main/worker interaction are outside that scope. The native harness
uses explicit application profiles. Finite observation comparisons establish
observed outcomes rather than bounded schedule coverage. Each guide defines
its supported execution policy and evidence.

## QNX implementation

| Role | API | Source |
| --- | --- | --- |
| Pause and release workers | `MsgSend` / `MsgReceive` / `MsgReply` | [Checkpoint transport](../native/qnx/checkpoint.c) |
| Retain state across replacement | `shm_open` / `mmap`, process replacement | [State](../native/process/state.hpp), [coordinator](../native/process/runner.cpp) |
| Check a live connection | `ConnectServerInfo` | [Kernel observer](../native/process/coid_observer.hpp) |
| Corroborate mutex waits | `devctl(DCMD_PROC_TIDSTATUS)` | [Mutex coordinator](../native/mutex/runner.cpp) |

The host sends a whole trial to the target. Scheduling decisions execute locally
on QNX, without a network round trip per grant. QNX service isolation makes
partial restart a useful test case: surviving processes and shared state can
outlive the replaced service.

## Verification and interpretation

Run `python -m pip install -e . pytest`, then `python -m pytest -q` in a fresh
clone. The suite fetches pinned dependencies and builds host examples with one
compiler job. It does not launch QNX.

The [scheduler study](scheduler-comparison.md) reports that random controlled
sampling found the included faults sooner. Bounded search's contribution is a
completed declared repair scope and replayable counterexample. A complete
uncontrolled gateway stress comparison is still missing. The existing ordinary
S-CORE component stress driver is a different workload; its partial native runs
must not be presented as a completed gateway comparison.

See [execution limits](../LIMITS.md), [engineering instructions](engineering-guide.md)
and the [frozen requirements](requirements.md) for details. SDK contents,
credentials, raw runs and submission materials stay outside Git.
