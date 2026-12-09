# Interleave

Check a QNX service repair against every ordering in a declared bounded search.

On QNX 8, the faulty S-CORE rollback registry passed 1000 ordinary test runs.
Interleave found its race on trial 5 by controlling the order at declared
checkpoints, replayed it 20/20, and checked the upstream fix against every order
in the same bounded search. A failing order becomes a replayable regression test.

For an automotive integration engineer reviewing a restart fix, that means a
repeatable regression gate: reproduce the original fault, then require the
candidate to complete the declared search. Process health alone cannot show
that a sensor gateway has stopped forwarding pre-restart samples as fresh.

## Run it

Requires Linux, Python 3.10+, CMake, a C++17 compiler and network access for pinned
dependencies. From a clone:

```sh
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -e .
interleave quickstart --output runs/first-run
```

The command builds the example, finds and reduces failures, replays them 20
times, checks both repairs and opens the review. This first run uses **Linux
processes**; the review labels its platform.

![Example review: a stale sample, replay and bounded repair](docs/assets/review-preview.svg)

*Example review layout. The generated page shows the recorded execution and
lets you inspect the failure, reduction, replay and repair.*

### Run on QNX 8.0

| | |
| --- | --- |
| QNX version | QNX SDP 8.0 (free [QNX Everywhere](https://www.qnx.com/getqnx) licence); target reports `QNX 8.0.0` |
| Target | QNX 8.0.0 x86_64 under QEMU/KVM, one vCPU (`com.qnx.qnx800.quickstart.qemu` image) |
| Toolchain | SDK `q++` with the `gcc_ntox86_64` variant (GCC 12.2.0), C++17, CMake toolchain [`cmake/qnx-x86_64.cmake`](cmake/qnx-x86_64.cmake) |

With the SDK installed ([setup guide](docs/engineering-guide.md#qnx-8-target-setup)):

```sh
interleave quickstart --native --output runs/first-qnx
```

This cross-builds the runners, boots a private QEMU guest, deploys and
fingerprints the binaries, runs the search, replay and repair checks on QNX and
stops the guest. Details and per-case commands: [toolbox](docs/toolbox.md).

### Where QNX is used

| What | Where |
| --- | --- |
| Workers block at checkpoints in `MsgSend`; the coordinator grants each step with `MsgReceive`/`MsgReply` on its own channel | [`native/process/protocol.hpp`](native/process/protocol.hpp) (`Server`, `Client`), [`native/qnx/checkpoint.c`](native/qnx/checkpoint.c) |
| Unmodified `pthread`/`std::mutex` programs controlled through a preload that turns each lock into a `MsgSend` checkpoint | [`native/mutex/hook.c`](native/mutex/hook.c), [`native/mutex/runner.cpp`](native/mutex/runner.cpp) |
| Connection death: `_NTO_CHF_COID_DISCONNECT`, `_PULSE_CODE_COIDDEATH`, kernel connection table read with `ConnectServerInfo` | [`native/process/coid_application.cpp`](native/process/coid_application.cpp), [`native/process/coid_observer.hpp`](native/process/coid_observer.hpp) |
| Resource manager (`resmgr_attach`, `iofunc`, `io_notify`) with `ionotify` and a registered pulse | [`native/process/notify_application.cpp`](native/process/notify_application.cpp) |
| Recorded QNX results: guest identity, deployed binary hashes, per-case outcomes | [`docs/requirements.md`](docs/requirements.md) (verification matrix), [`docs/*-validation.json`](docs/) |

## Verified QNX cases

| QNX 8 case | Original failure | Replay | Repaired search |
| --- | --- | --- | --- |
| Pinned S-CORE rollback registry | Normal order passes; fails at k=1 | 20/20 | 22 trials, k=0–2 clean |
| Gateway readiness/cursor race | Normal order passes; fails at k=1 | 20/20 | 45 trials, k=0–2 clean |
| Connection-death notification | Normal order passes; fails at k=1 | 20/20 | 14 trials, k=0–2 clean |
| [Sensor: old sample replayed after restart](docs/sensor-cases.md) | 0/1000 ordinary; fails on trial 17, k=1 | 20/20 | 30 trials, k=0–2 clean |
| [Sensor: torn IMU sample](docs/sensor-cases.md) | 0/1000 ordinary; fails on trial 6, k=1 | 20/20 | 12 trials, k=0–2 clean |
| [Sensor: fusion pairs frames from different moments](docs/sensor-cases.md) | 0/1000 ordinary; fails on trial 5, k=1 | 20/20 | 12 trials, k=0–2 clean |
| [Resource manager: ionotify pulse lost](docs/resource-manager-case.md) | Normal order passes; fails on trial 5, k=1 | 20/20 | 8 trials, k=0–2 clean |

Gateway and registry were rechecked through the public native quickstart at
runtime revision `34908af`. Gateway, registry and the connection case were all
rechecked on the current runner (`ba126d7`), which adds the resource-manager case.
Exact source pins are in the [verification matrix](docs/requirements.md).
S-CORE reproduces a published component failure and repair with unchanged
synchronization files; the gateway and connection cases are report-inspired examples.
The three sensor cases are owned, ordinary `std::mutex` tests with no Interleave
code, run through the [QNX synchronization adapter](docs/synchronization-adapter.md).
The resource-manager case is an owned QNX driver (`dispatch`/`iofunc`, `ionotify`,
pulses) whose faulty `io_notify` omits the waiting-input check.
Current upstream `main` (`7536f81`) still carries those repaired files byte for byte.

## Does ordinary testing find these?

[Measured on QNX 8](docs/stress-baseline.md), it depends on the fault. The
S-CORE registry fault never appeared in 1000 ordinary runs of the faulty build;
Interleave found it on trial 5 and replayed it 20/20, using the same deployed
binaries. The gateway race is the opposite: QNX's own scheduling exposed it in
almost every ordinary run, so there Interleave adds a fixed witness and the
bounded repair check, not discovery. The opt-in `qnx_wake_handoff_v1` order
models QNX's hand-off of a released mutex to the woken worker; with it the
gateway fails on its first, normal order while the registry still needs one
forced switch, the same split the QNX runs showed (Linux processes so far).

## Why QNX

QNX message passing pauses and releases the workers locally on the target.
Separate services and shared memory survive a process replacement, so a healthy
replacement can be checked for correct recovery behavior.

The result is **repair coverage within the declared scope**. The gain over
ordinary runs comes from controlling the order at checkpoints. Among controlled
policies, [random choices at the same checkpoints](docs/scheduler-comparison.md)
found these small faults sooner than the bounded search; what the bounded
search adds is a complete check of the repair within its bounds.

<details>
<summary><strong>More: native setup, application integration and methodology</strong></summary>

- [Run the one-command QNX quickstart and integrate your own code](docs/toolbox.md).
- [Codelab: reproduce a race every time with QNX message passing](docs/codelab-message-passing-order.md).
- [Recovery contracts and ordinary service observations](docs/recovery-contracts.md).
- [Execution limits and result meanings](LIMITS.md).
- [Engineering guide](docs/engineering-guide.md) and [frozen requirements](docs/requirements.md).

</details>

Source and tests are MIT licensed. Third-party components retain their licenses.
