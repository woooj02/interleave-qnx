# Sensor-data ordering cases

Three ordinary multi-threaded tests cover sensor-data faults that are caused by
the order of operations, not by timing. Each builds twice from one source file:
`-before` (faulty) and `-after` (repaired, `FIXED_REVISION`). They use only
`std::mutex` and `std::thread`; they include no Interleave header, link no
Interleave library and supply no checkpoint or custom checker. The QNX
synchronization adapter controls their mutex calls, and the test's own exit
code is the failure predicate ([adapter scope](synchronization-adapter.md)).

| Test | Faulty behavior | Repair | Failure exits |
| --- | --- | --- | --- |
| `sensor-replay` | After a restart, a re-sync worker checks that a buffered sample is newer in one critical section and writes it in another. The live sample lands in between and is overwritten by the older one: readers see the sequence go backwards, or the slot ends on an old sample. | Compare and write in one critical section. | 42 sequence went backwards; 44 slot not on the newest sample |
| `sensor-torn` | The publisher writes an IMU sample's sequence and acceleration, then its timestamp, in two critical sections. A reader can copy a sample whose timestamp belongs to the previous update. | Write the whole sample in one critical section. | 42 torn sample |
| `sensor-fusion` | Camera and lidar slots have separate mutexes. Fusion can pair camera frame N with lidar frame N−1. | Publish and read the pair under one mutex. | 42 mismatched pair fused |

Exit 43 would be an unexpected execution error and is inconclusive; 64 is a
usage error. These are owned, reduced examples of known fault patterns, not
discoveries in third-party code.

## Scope

In scope: orderings of mutex operations between the declared worker threads.
Out of scope: deadline misses, sample age, clock or timestamp correctness after
a restart, lock-free code (atomics or seqlocks are not scheduling points), and
real process restarts. `sensor-replay` models the restart as state that survived
it; process replacement is covered by the gateway case.

## Build and run

Linux, ordinary scheduling only:

```sh
cmake -S examples/sensor -B build-sensor && cmake --build build-sensor --parallel 1
build-sensor/sensor-torn-before --repeat 1000
```

QNX 8 x86_64, controlled, with the deployment from the adapter guide:

```sh
cmake -S examples/sensor -B build-qnx-sensor -DCMAKE_TOOLCHAIN_FILE="$PWD/cmake/qnx-x86_64.cmake"
cmake --build build-qnx-sensor --parallel 1
cp build-qnx-sensor/sensor-* build-qnx-mutex/
interleave --build-dir build-qnx-mutex --target interleave-native --remote-dir /tmp/interleave deploy \
  --program sensor-replay-before --program sensor-replay-after
interleave --build-dir build-qnx-mutex --target interleave-native --remote-dir "$RELEASE" \
  run campaigns/sensor/replay_faulty.json --output runs/sensor-replay-faulty --progress
interleave --build-dir build-qnx-mutex --target interleave-native --remote-dir "$RELEASE" \
  replay runs/sensor-replay-faulty/witness.json --runs 20 --output runs/sensor-replay-replay --progress
interleave --build-dir build-qnx-mutex --target interleave-native --remote-dir "$RELEASE" \
  run campaigns/sensor/replay_fixed.json --output runs/sensor-replay-fixed --progress
interleave compare runs/sensor-replay-faulty/report.json runs/sensor-replay-fixed/report.json \
  --output runs/sensor-replay-comparison
```

Use `torn` or `fusion` in place of `replay` for the other two.

## Results

Linux: the repaired builds pass ordinary runs in CI. Ordinary runs of the
faulty builds usually pass too; that is not treated as evidence either way.

QNX 8.0.0 x86_64, one QEMU guest boot with one CPU, public `deploy`, `run`,
`replay`, `compare` and `audit` commands, default completion policy. The
ordinary baseline is the same deployed executable without the preload.

| Test | Ordinary faulty runs | Controlled search | Reduction | Replay | Repaired search |
| --- | --- | --- | --- | --- | --- |
| `sensor-replay` | 0 failures in 1000 | Normal order passes; fails on trial 17 at k=1, exit 44 | 10 forced choices → 2 | 20/20 | 30 trials, k=0–2 clean |
| `sensor-torn` | 0 failures in 1000 | Normal order passes; fails on trial 6 at k=1, exit 42 | 12 forced choices → 1 | 20/20 | 12 trials, k=0–2 clean |
| `sensor-fusion` | 0 failures in 1000 | Normal order passes; fails on trial 5 at k=1, exit 42 | 16 forced choices → 2 | 20/20 | 12 trials, k=0–2 clean |

The repaired builds also passed 1000 ordinary runs each. Each saved faulty
report passed the stored-evidence audit, and each before/after comparison
exited 0. Recorded failing outputs: `reads=4,4 final=5` (the slot ended on
buffered sample 5, not live sample 6), `seq=1 stamp_us=0` (sequence 1 with the
previous timestamp), and `camera=0 lidar=2` (fusion paired different frames).
These are measurements of these small tests in the declared guest, not
deadline or coverage claims beyond the bounded search.
