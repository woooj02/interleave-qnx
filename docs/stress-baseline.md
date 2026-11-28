# Ordinary-scheduling baseline

Would ordinary testing find these faults without Interleave? This page records
what happens when the OS scheduler alone decides the order: no checkpoints, no
controller, no preload. It compares outcomes, not speed.

## Protocol (declared before the QNX runs)

**Gateway.** [`examples/stress/gateway_stress.cpp`](../examples/stress/gateway_stress.cpp)
is an ordinary program with the same defect as the controlled gateway case: the
restarted gateway makes its session ready before installing its forwarding
cursor. Publisher, consumer and gateway are separate processes over
process-shared memory with a robust mutex and condition variable. Each run kills
the gateway at a seeded random moment (0–20 ms after start) and starts a
replacement, which asks the publisher for its boundary and activates. A run is
**stale** if any sample delivered in the new session is not strictly above the
publisher's captured boundary. The repaired build must also deliver at least one
fresh sample. A timeout or abnormal exit is an execution error, reported in the
denominator and never counted as clean.

It is a separate program, not the instrumented gateway with its checkpoints
turned off: removing the controller changes how the workers hand over data, so
"the same binary without control" would not be the same workload. The defect,
the repair and the freshness rule are the same.

**Cohorts, results reported whatever they are:**

| Cohort | Build | Runs | Purpose |
| --- | --- | --- | --- |
| Positive control | faulty, `--window-us 1000` | 100 | The checker must see stale delivery when the window is held open. If it doesn't, the experiment is invalid |
| Ordinary, faulty | faulty | 1000 (10 × 100, seeds 1–10) | How often the race shows up on its own |
| Ordinary, repaired | fixed | 1000 (seeds 1–10) | The repair delivers fresh data and no stale data |
| Ordinary, faulty, busy | faulty + an equal-priority busy loop | 100 (seed 11) | Adds time-slice preemption pressure |

**Amendment, before any counted run:** two attempts stopped at the strict 80 °C
limit with no completed batch, and an excluded 3-run smoke check per cohort
showed the busy cohort takes about 8 s per run at the 5% quota, so it is cut
from 1000 to 100 runs. The smoke check also saw 3 of 3 ordinary faulty runs go
stale; that is why its counts are kept out of the results. All attempts remain
under `runs/` with their thermal receipts.

**Amendment 2, after attempt 3 (counts not used):** attempt 3 stopped at the
temperature limit after two batches, and 12 of its 200 runs ended in a harness
error: QNX returned `EINVAL` from the shared condition variable after a gateway
was killed while waiting on it. The program now gives the gateway its own
condition variable and recreates it before the replacement starts. Each cohort
now runs on its own fresh guest boot, so a temperature stop discards only that
cohort's attempt; attempts are never pooled. Attempt 3's partial counts (stale
in 96 of the 100 positive-control runs and 92 of the first 100 ordinary faulty
runs) are kept under `runs/` and are not used below.

**Environment:** QNX 8.0 x86_64 under QEMU/KVM, one guest vCPU, the guest held
to 5% of one host core, the strict temperature guard (start below 62 °C, stop at
80 °C). A thermal stop leaves an incomplete cohort that is reported as such and
not pooled with another boot. Binaries are built with
`q++ -Vgcc_ntox86_64 -std=gnu++17 -O2`; their SHA-256 hashes are recorded.

**Component (S-CORE rollback registry).** Ordinary cohorts of the unchanged
reduced component test, without preload or control, were run before this page
was written: faulty 1000 runs and repaired 1000 runs on separate fresh boots. A
controlled cohort uses the same deployed binaries through the public `deploy`,
`run`, `replay` and `compare` commands.

## Results

The two cases point in opposite directions. Each attempt is reported on its own;
nothing is pooled across boots.

**Component: ordinary scheduling never showed the fault; Interleave did.**

| S-CORE rollback registry on QNX 8 | Result |
| --- | --- |
| Faulty, ordinary scheduling, 1000 runs | 0 failures, 0 execution errors |
| Repaired, ordinary scheduling, 1000 runs (another boot) | 0 failures, 0 execution errors |
| Faulty, Interleave (third boot) | normal order clean, failure on trial 5 at k=1, replay 20/20 |
| Repaired, Interleave | clean through k=1 in 8 trials |

All six deployed files (both test programs, the adapter runner and library,
the upstream license and notice) have identical SHA-256 hashes in the three
deployments. Ordinary runs include natural thread startup, while the adapter
searches the phase after the first join, so the execution policies differ even
though the bytes are the same. Current upstream `main` (`7536f81`, 26 Nov 2026)
carries byte-identical `rollback_synchronization.{h,cpp}` and
`transaction_log_rollback_executor.cpp` to the repaired revision checked here.

**Gateway: ordinary QNX scheduling exposes the race in almost every run.**

| Attempt (faulty build unless noted) | Runs | Stale | Harness errors | Status |
| --- | --- | --- | --- | --- |
| Attempt 3, positive control (first program version) | 100 | 96 | 4 | Stopped at 80 °C after this batch |
| Attempt 3, ordinary (first program version) | 100 | 92 | 8 | Stopped at 80 °C |
| 4, ordinary, attempt 1 | 300 | 286 | 14 | Stopped at 80 °C |
| 4, ordinary, attempt 3 | 100 | 93 | 7 | Guest stopped answering after this batch |
| 4, ordinary with busy loop | 100 | 100 | 0 | **Complete** |
| 4, repaired | — | — | — | Three attempts stopped at the temperature limit before a batch finished |
| 4, positive control | — | — | — | Guest stopped answering during the batch |

Every faulty run that finished without a harness error delivered a stale
sample. On QNX the woken forwarder gets the mutex as soon as activation releases
it, so the gap between "ready" and "cursor installed" is reached without any
forced switch. Interleave's default completion order (continue the running
worker) does not model that hand-off, which is why its normal order passes and
its search needs k=1. On this case Interleave adds a fixed witness, replay and
the bounded repair check, not discovery. The excluded smoke check saw the
repaired build deliver fresh data with no stale sample in 3 of 3 runs, and Linux
runs saw 0 stale in 400; there is no completed repaired QNX cohort.

**Follow-up, a hand-off order.** The opt-in process-backend policy
`qnx_wake_handoff_v1` runs a worker woken by the previous grant next, at no
switch cost. Run afterwards with Linux processes (not QNX), the default campaigns give:

| Campaign | Default order | Hand-off order |
| --- | --- | --- |
| Gateway, faulty | k=0 clean (5 trials), fails at k=1, trial 8 | fails on trial 1, the normal order |
| Gateway, repaired | clean through k=2, 45 trials | clean through k=2, 60 trials |
| Registry, faulty | k=0 clean, fails at k=1, trial 5 | k=0 clean, fails at k=1, trial 5 |
| Registry, repaired | clean through k=2, 22 trials | clean through k=2, 22 trials |

The hand-off order reproduces the split above: the gateway race is the normal
order, the registry race still needs a forced switch. In the failing trace the
forwarder, woken when activation makes the session ready, runs before the
cursor is installed. The policy's witness replayed 10/10 with Linux processes.
Three guarded QNX attempts of these eight campaigns (27 Nov) stopped at the
temperature limit: two during guest boot, one after it had rerun only the
default-order gateway campaigns (faulty: trial 8 at k=1; repaired: clean
through k=2 in 45 trials, as in the recorded acceptance). The hand-off order
has not run on QNX.

**Harness defect, not fixed:** after a gateway is killed while waiting, QNX
sometimes returns `EINVAL` from the shared mutex or condition variable (4–8% of
runs), and twice the guest stopped answering. Giving the gateway its own
condition variable did not remove it. These runs are counted as errors, never as
clean or stale.

## What this does and doesn't show

A count of zero failures in N ordinary runs is an observation on this guest and
workload, not a probability for other machines. More vCPUs, other priorities or
other load can change it: the same faulty gateway went stale in 2 of 500 runs on
12 Linux cores with a polling build, but in almost every run on one QNX vCPU. Interleave's claim is narrower: within the declared
checkpoints and switch bound it finds the order, replays it on demand, and
checks the repair against every order in that scope.
