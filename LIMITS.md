# Execution limits

Interleave searches declared scheduling points. A completed bounded search
does not cover every OS instruction order or establish production deadlines,
safety certification, or whole-system determinism. A trace corroborates an
execution; it does not expand the search scope.

## Results

- `run`: 0 = bounded clean, 1 = violation found, 2 = inconclusive or invalid.
- `replay`: 0 = every requested attempt reproduced the same predicate;
  otherwise 2. Incomplete attempts stay in the denominator.
- `compare`: 0 = compatible failing baseline followed by bounded clean;
  1 = candidate still fails; 2 = incompatible, inconclusive, or no baseline failure.
- `audit`: checks saved records. It does not execute QNX again or establish
  the trustworthiness of the record's origin.
- `recovery-compare`: 0 = observed repair in two matching finite windows,
  1 = candidate violation, 2 = incomplete/incompatible evidence or no baseline
  violation. This command establishes no bounded schedule coverage. Its offline
  review preserves supplied records without authenticating their origin.

Always use a fresh output directory. Interrupted and failed journals are
preserved. Replays bind the application, inputs, controller, and checker
fingerprints; old evidence must be used with its original code revision.

## Recovery harness

The gateway consumer is a separate observer. Its acknowledgement completes
one forwarding segment; the consumer's internal instructions are not searched
independently. Restart placement is a search choice and costs no preemptions.
Switches away from workers that could continue consume the switch budget.

The default completion order continues the running worker. QNX can instead
hand a released mutex straight to a woken waiter, so an order that real QNX
scheduling produces may need a forced switch here: the gateway race passes
Interleave's normal order but appears in almost every ordinary QNX run
([measurements](docs/stress-baseline.md)). The opt-in process-backend policy
`--completion-policy qnx_wake_handoff_v1` runs a worker that the previous grant
made runnable next, at no switch cost. It approximates hand-off at checkpoint
granularity and assumes the releasing worker needs the lock again, which is not
always true. Measured so far only with Linux processes; recorded QNX acceptance
evidence and the review use the default policy.

Freshness means the correct publisher source and a sequence strictly above
the publisher's captured watermark for that session. The ledger is independent
of the gateway and gets the watermark from the publisher. Fixed variants must
deliver fresh data; dropping everything cannot pass.

## Optional mutex adapter

The current target is QNX 8 x86_64. The main thread creates the declared workers
and then joins; workers start the searched phase at that join boundary. Main
setup and postconditions, startup races, and main/worker interaction are outside
the search. Intercepted condition waits, timed waits, barriers, blocking rwlocks,
semaphores, and unsupported process/thread lifecycle operations are inconclusive.

The scheduling scope includes executable pthread calls, the executable's public
libc++ mutex calls, and subsequent calls on observed mutexes. Private runtime
locks are excluded. The C++ API entry count must match native requests; a
missing operation is inconclusive. Unrecognized direct pthread library callers
are rejected unless their mutex is already observed. Public C++ API calls from
unrecognized libraries are rejected even on observed mutexes. The immutable ELF caller map
is built before workers start. Application waits remain unsupported behind C++
wrappers.
This is an execution projection; runtime initialization is not systematically
enumerated, and replay rates remain observations.

Only declared test exit codes count as assertion failures. An exit-code replay
checks that same code, not an inferred cause. Successful completion with no
verified mutex acquisition is inconclusive. Kernel mutex waits and a native
EDEADLK rejection are distinct outcomes. Replay identity covers the three
executables and declared inputs, not every dynamically loaded dependency.

The sensor-data cases cover ordering of mutex operations only. They do not
check sample age, deadlines, clock or timestamp correctness after a restart,
lock-free publication, or a real process restart.

The resource-manager case uses one single-threaded manager, one reading and one
reader. It does not cover multi-threaded managers, `select()`/`poll()`, blocking
reads, unblock handling or timing.

## Measurements

Linux runs are host evidence, not QNX execution. Native numbers are observations
on a specified guest, workload, and execution policy. Task CPU quotas and cooling
pauses can affect timing. Random controlled scheduling and uncontrolled stress
are different baselines; neither a sampled clean run nor a large test count is
a proof that no bug exists. See the [experiment protocol](docs/scheduler-comparison.md).
