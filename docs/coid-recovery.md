# QNX connection recovery profile

The optional `coid` profile exercises a documented QNX application recovery
failure: a death notification for an old server can arrive after the connection
ID has been reused. Blindly detaching the ID from that notification disconnects
the live replacement. Process-health checks alone do not establish that the
client still has a usable connection.

The [QNX ChannelCreate reference](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/c/channelcreate.html)
describes this hazard for `_NTO_CHF_COID_DISCONNECT` and
`_PULSE_CODE_COIDDEATH`. This profile implements that documented application
misuse class. It does not establish a new QNX kernel defect or a discovery in an
independently maintained application.

## Execution and contract

The coordinator starts a server endpoint and a connection manager. Two manager
threads compete: one handles the death notification, the other replaces the
connection. Each actor waits in the existing timed QNX `MsgSend` checkpoint API;
the coordinator retains `rcvid_t` and grants progress with `MsgReply`.

The search chooses both server-restart placement and eligible actor order. Its
declared fault domain is grants 0 and 1, before or after the notification actor's
arming step. The coordinator sends SIGKILL to its own original server child,
reaps it, and starts a replacement endpoint. The kernel generates the death
pulse. The manager does not manufacture one with `MsgSendPulse`.

The arming step exposes the competing reconnect operation. At zero preemptions,
the handler can finish before replacement; the search must complete both fault
placements before increasing the bound. Reconnection between receiving the
pulse and cleaning up the ID is a searched ordering choice. Placing the fault
costs zero preemptions; switching from an eligible actor still counts.

The coordinator independently queries the manager's kernel connection table
before and after the schedule. It also makes its own RPC to the expected
server, checking its generation and liveness. The `live-connection` contract
requires the manager's exact connection ID to identify that live endpoint.
The [ConnectServerInfo reference](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/c/connectserverinfo.html)
specifies that a missing ID can return the next higher one. The oracle compares
the returned ID, peer PID, channel and dead-server flag rather than treating a
positive return as success.

Missing probes, contradictory notification order, unsupported platforms and a
late trial that does not actually reuse the numeric ID are inconclusive. They
cannot become a clean repair claim. A no-restart control retains and probes the
original connection without processing a fabricated notification.

## Repair and synchronization

The faulty manager blindly calls `ConnectDetach(pulse.value.sival_int)`. The
repair checks `ConnectServerInfo(0, coid, nullptr)` and keeps a currently live
connection. Both the query/cleanup sequence and connection replacement use the
same application mutex. Checking first and releasing that mutex before detach
would introduce another identity race. Checkpoints stay outside this mutex.

The coordinator holds the manager alive until it completes its independent
observation. Every trial owns its child processes and shared-memory object.
Unsupported control, timeout or failed shutdown invalidates the trial and
cleans up those owned resources.
The endpoint's receive is timed and checks a retained connection to the
coordinator's channel, so coordinator loss also retires a peer that has no actor
grant connection. The optional
`interleave-coid-before --probe-parent-loss` check exercises that path and checks
both process exit and shared-memory removal.

## Build and reproduce

The binaries are built only for QNX 8. Linux process and threaded backends reject
the profile before starting a runner. The regular QNX build adds
`interleave-coid-before` and `interleave-coid-after`; deployment includes them
only as a complete pair and checks their QNX identity and SHA-256 values.

```sh
python tools/build_qnx.py --jobs 1
python tools/qnx_vm.py start --cpus 1
export INTERLEAVE_SSH_CONFIG="$PWD/.cache/qnx-native/ssh/config"
interleave --build-dir build-qnx --target interleave-native \
  --remote-dir /tmp/interleave deploy
# Use the versioned remote_dir returned by deploy for each following command.
interleave --build-dir build-qnx --target interleave-native \
  --remote-dir /tmp/interleave/release-REPLACE run campaigns/coid_faulty.yaml \
  --output runs/coid-faulty
interleave --build-dir build-qnx --target interleave-native \
  --remote-dir /tmp/interleave/release-REPLACE replay runs/coid-faulty/witness.json
interleave --build-dir build-qnx --target interleave-native \
  --remote-dir /tmp/interleave/release-REPLACE run campaigns/coid_fixed.yaml \
  --output runs/coid-fixed
interleave audit runs/coid-faulty/report.json
interleave audit runs/coid-fixed/report.json
interleave compare runs/coid-faulty/report.json runs/coid-fixed/report.json
python tools/qnx_vm.py stop
```

The standard exit codes, reduction journals, replay denominator and audit rules
apply. These commands require actual target evidence: host oracle tests and a
successful cross-build alone do not establish native conformance. Existing
historical receipts retain their original source and checker fingerprints.
The 600-second wall budget permits cooling pauses between whole trials on a
resource-limited laptop. Both comparison roles retain the same 100-trial,
12-grant and k=2 caps. A cooling pause does not grant another search decision.

The [native validation receipt](coid-validation.json) pins the tested source and
retained artifact hashes. On QNX 8.0.0, both zero-preemption fault placements
passed; the first failure occurred at k=1 on trial 4, replayed 20/20, and the
repair completed 14 trials through k=2. Reduction removed three ordering
constraints (4 to 1), while all four executed grants and one restart remained.
The no-restart, invalid-manifest recovery and coordinator-loss checks passed.
A rerun on the current runner (`ba126d7`, which adds the resource-manager case)
gave the same figures: first failure at k=1 on trial 4, a one-constraint
witness, replay 20/20, 14 repaired trials through k=2, and passing comparison
and audit.
These results describe this declared profile, not arbitrary application orders.

## Engineering map

| File | Responsibility |
| --- | --- |
| `native/process/coid_application.cpp` | Real endpoint, notification and reconnect actors; faulty/repaired application mutex transitions |
| `native/process/coid_observer.hpp` | Independent kernel-table and RPC observations in the coordinator |
| `native/process/runner.cpp` | Searched fault, owned process lifecycle, stable checkpoints and grant control |
| `src/interleave/contracts.py` | Strict `live-connection` oracle and inconclusive preconditions |
| `campaigns/coid_*.yaml` | Shared bounds and fault-placement domain for both comparison roles |

This extends the existing engine, installed coordinator, reduction, replay and
campaign reports. The six-stage offline gateway/registry review remains a
separate view of its retained acceptance bundle. The frozen baseline still
requires the original gateway and registry gates; this optional profile does
not replace them.
