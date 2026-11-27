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

Pending.

## What this does and doesn't show

A count of zero failures in N ordinary runs is an observation on this guest and
workload, not a probability for other machines. More vCPUs, other priorities or
other load can change it (a 12-core Linux sanity run of the faulty gateway saw
2 stale runs in 500). Interleave's claim is narrower: within the declared
checkpoints and switch bound it finds the order, replays it on demand, and
checks the repair against every order in that scope.
