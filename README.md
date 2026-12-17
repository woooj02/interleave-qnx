# Interleave

**Find the timing bugs that normal tests miss in QNX services, replay them on demand, and prove the fix works.**

## The problem

Some bugs only appear when threads or processes run in one unlucky order. For example, a sensor service
restarts and an old reading gets passed on as if it were new. Normal tests run the code many times and
hope to hit that order. Often they never do: a real bug from the open-source S-CORE automotive project
passed **1,000 out of 1,000** normal test runs on QNX 8.

## What Interleave does

You mark a few checkpoints in your code. Interleave then decides which worker runs next at each one.

1. **Find.** It tries different orders, within a limit you set, until something breaks.
   It found the S-CORE bug on try 5.
2. **Shrink.** It cuts the failing order down to the smallest one that still fails.
3. **Replay.** It runs that exact order again whenever you want: 20 times out of 20.
4. **Check the fix.** It runs the repaired code through every order in the same search.
   If all of them pass, the fix holds within those limits.

The failing order is saved, so it becomes a regression test you can keep.

## Results on QNX 8.0

| Bug | Caught by normal runs | Replayed | Fixed version |
| --- | --- | --- | --- |
| S-CORE rollback registry (real upstream bug) | 0 of 1,000 | 20/20 | passes all 22 orders |
| [Sensor: old sample sent again after restart](docs/sensor-cases.md) | 0 of 1,000 | 20/20 | passes all 30 orders |
| [Sensor: half-updated IMU reading](docs/sensor-cases.md) | 0 of 1,000 | 20/20 | passes all 12 orders |
| [Sensor: fusion mixes frames from different moments](docs/sensor-cases.md) | 0 of 1,000 | 20/20 | passes all 12 orders |
| Gateway restart race | almost every run | 20/20 | passes all 45 orders |
| Lost "connection died" notice | not measured | 20/20 | passes all 14 orders |
| [Driver loses an `ionotify` wake-up](docs/resource-manager-case.md) | not measured | 20/20 | passes all 8 orders |

Normal-run counts and how they were measured: [stress baseline](docs/stress-baseline.md).
Exact versions and binary hashes: [verification matrix](docs/requirements.md).

## How it uses QNX

Each worker pauses at a checkpoint by sending a QNX message to Interleave's coordinator, and only
continues when the coordinator replies. That is QNX's own message passing, so the control happens on
the target itself.

| What | Where |
| --- | --- |
| Pause and release workers with `MsgSend` / `MsgReceive` / `MsgReply` | [`native/process/protocol.hpp`](native/process/protocol.hpp), [`native/qnx/checkpoint.c`](native/qnx/checkpoint.c) |
| Control ordinary `std::mutex` / `pthread` programs without changing them | [`native/mutex/hook.c`](native/mutex/hook.c), [`native/mutex/runner.cpp`](native/mutex/runner.cpp) |
| Detect a dead connection (`_PULSE_CODE_COIDDEATH`, `ConnectServerInfo`) | [`native/process/coid_application.cpp`](native/process/coid_application.cpp) |
| Test a real resource manager (`resmgr_attach`, `iofunc`, `ionotify`) | [`native/process/notify_application.cpp`](native/process/notify_application.cpp) |

## Try it

**On Linux (no QNX needed).** Needs Python 3.10+, CMake and a C++17 compiler.

```sh
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -e .
interleave quickstart --output runs/first-run
```

This builds an example, finds the bug, shrinks it, replays it 20 times, checks two fixes and opens a
review page in your browser.

![Example review page](docs/assets/review-preview.svg)

**On QNX 8.0.** Needs the free [QNX Everywhere](https://www.qnx.com/getqnx) SDK
([setup guide](docs/engineering-guide.md#qnx-8-target-setup)).

```sh
interleave quickstart --native --output runs/first-qnx
```

This cross-compiles the programs, boots a QNX virtual machine, runs the same steps on QNX and shuts it down.

| | |
| --- | --- |
| QNX version | QNX SDP 8.0; the target reports `QNX 8.0.0` |
| Target | QNX 8.0.0 x86_64 in QEMU/KVM, one CPU |
| Toolchain | `q++ -Vgcc_ntox86_64` (GCC 12.2.0), C++17, [`cmake/qnx-x86_64.cmake`](cmake/qnx-x86_64.cmake) |

## Limits

Interleave only controls the order at the checkpoints you mark, up to the limit you set. A clean result
means "no failure in that search", not "no bugs anywhere". It does not certify safety or real-time
deadlines. Details: [LIMITS.md](LIMITS.md).

## Learn more

- [Tutorial: make a race happen every time with QNX message passing](docs/codelab-message-passing-order.md)
- [Use Interleave on your own code](docs/toolbox.md)
- [Glossary: the terms in plain English](docs/glossary.md)
- [Engineering guide](docs/engineering-guide.md)

MIT licensed. Third-party code keeps its own license.
