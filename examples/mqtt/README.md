# Check a real MQTT recovery boundary

This experiment uses an **unmodified Eclipse Mosquitto 2.x broker** and its
official CLI clients. It publishes three retained versions, gracefully stops
the owned broker, restarts it from its own temporary persistence file, and
subscribes before publishing the next version. No Interleave checkpoints,
custom broker oracle, or broker source modifications are needed.

With Mosquitto and `mosquitto_pub`/`mosquitto_sub` installed:

```sh
python -m pip install -e .
python examples/mqtt/recovery.py --output runs/mqtt-recovery
```

The broker is bound to loopback on an automatically selected port. The script
uses only its own child processes and temporary configuration, never a system
broker or an existing client configuration. All children stop on exit. Use a
new output directory; the script never overwrites an earlier experiment.
The automated integration uses Ubuntu 24.04 and Mosquitto 2.0.18. Subscriber
debug output runs through an owned local terminal so the SUBACK barrier is
visible immediately rather than waiting for a buffered pipe to flush.

## What it decides

The broker reloads retained version 11 and delivers it to the new subscriber,
then delivers newly published version 12. The same captured observations are
checked by the public `interleave recovery-check` command:

| Declared application requirement | Expected assessment | Why |
| --- | --- | --- |
| Latest state | Clean | Retained 11 followed by current 12 is permitted. |
| Only fresh events after the publisher fence of 11 | Violation | Delivering 11 again violates that requirement. |
| Complete event history after cursor 8 | Violation | Retained state did not preserve events 9 and 10. |
| Fresh events, client configured with `mosquitto_sub -R` | Clean in this finite experiment | The client excludes retained delivery and observes 12. |

The last row changes actual receiver behavior while retaining the fresh-event
contract. It does not relax the contract to make the first trace pass. The
publisher is quiescent during both subscription handshakes, so their exact
publisher fence is known. SUBACK and the retained observation establish
registration barriers; there are no arbitrary startup sleeps. Both receivers
finish their declared message counts before their capture is marked complete.

## Recover queued events and preserve subscription context

Retained state and an event history are different requirements. Run the second
experiment to check a real buffered-event repair and a continuity requirement:

```sh
python examples/mqtt/event_recovery.py --output runs/mqtt-events
```

The reader first observes retained cursor 8, then disconnects with a durable
subscription. The publisher commits non-retained events 9, 10 and 11 while
the reader is absent. The broker gracefully stops and reloads its persistence
file. Each case then reconnects the reader and publishes event 12. A stable
client ID with `-c` preserves the subscription and its queued events; omitting
`-c` replaces it. The workload and publisher values remain the same.

Three independent executions provide a reference, a reset and a repair:

| Requirement | Reset subscription | Preserved subscription |
| --- | --- | --- |
| Buffered history after cursor 8, at least once and in order | Violation: 9–11 missing | Clean: 9–12 observed |
| Fresh events after each run's own subscription cut | Clean after new cut 11 | Clean after preserved cut 8 |
| Preserve the original logical subscription and semantic output | Violation against reference | Clean against reference |

The third row declares the stronger `isolated` relation from the recovery
contract guide. A locally valid *new* subscription is insufficient when the
application requires the *old logical subscription* to survive. The repair
is a separate broker execution, not a comparison of a trace with itself.
Queued payloads arriving before a reconnect's SUBACK remain in the capture.

Both outcomes follow documented MQTT session behavior. A new subscription is
legitimate when the application permits it; the continuity failure applies
only when preserving the original subscription is an explicit requirement.
QoS 1 does not imply a general exactly-once guarantee. These tests use a finite
workload and graceful broker stop, not crash/power-loss recovery.

Results include the observations, contracts and assessments plus `summary.json`.
The installed broker version and binary hash are recorded in the local output.
This is an application-integration check of documented protocol behavior,
**not a newly discovered Mosquitto defect**, a proof of exactly-once delivery,
a power-failure test, or systematic schedule coverage.

## QNX connection and scope

QNX maintains [Mosquitto port build instructions](https://github.com/qnx-ports/build-files/tree/main/ports/mosquitto)
and the [QNX Mosquitto source port](https://github.com/qnx-ports/mosquitto).
That makes the integration relevant to a QNX ecosystem component. This
repository's automated Mosquitto experiment runs on **Linux**, not QNX. The
independent broker integration must not be counted as native QNX execution.
Native QNX evidence belongs to the separate scheduling/restart campaigns.

The pinned QNX-maintained source can also be built without changing its broker
code. Host CI builds that revision and repeats both experiments, in addition to
the distribution broker checks. For a licensed SDP 8 x86_64 installation:

```sh
python examples/mqtt/build_qnx.py --sdk-root .cache/qnx800 --output build-qnx-mosquitto
export INTERLEAVE_SSH_CONFIG=.cache/qnx-native/ssh/config
python examples/mqtt/qnx_recovery.py --target interleave-native \
  --binary build-qnx-mosquitto/src/mosquitto --output runs/mqtt-qnx
```

The native command requires an already running private QNX 8 guest and official
host MQTT clients. It verifies the target identity, pinned broker bytes and
version, stages upstream licenses, and uses private SSH forwarding to a guest
loopback listener. Only its own broker, tunnel and scratch directories are
managed. It does not modify an installed broker or host configuration. The
minimal build omits TLS and plugins for this isolated component test; it is not
a production configuration. Keep compiler jobs at one and apply the machine's
CPU/temperature limits before compiling or starting a guest.

Native execution of this new broker path is **under acceptance**. A cross-build
receipt or successful Linux experiment alone must not be counted as QNX execution.

## Diagnose different readers on one broker

```sh
python examples/mqtt/multi_recovery.py --output runs/mqtt-readers
```

Three readers run concurrently after the same broker restarts. The gauge needs
the latest state, the event reader needs history after cursor 8, and an audit
reader must preserve its original logical subscription. Every prepared case
uses the same publisher records and completes its protocol checks.

| Prepared receiver configuration | Gauge | Event reader | Audit reader |
| --- | --- | --- | --- |
| Reference: both durable subscriptions preserved | Valid latest state | History 9–12 | History 9–12 |
| Reset event reader only | Valid latest state | Missing 9–11 | Unchanged history |
| Also exercise a reset of the supposedly unaffected audit reader | Valid latest state | History 9–12 | Missing 9–11; changed logical subscription |
| Repair: preserve both subscriptions | Valid latest state | History 9–12 | Unchanged history |

The public checker must name exactly the affected reader in each faulty case.
`repair-events-reset/review/index.html` and
`repair-collateral-reset/review/index.html` compare the actual observations
against the repair under the same three-flow contract and reference. This
demonstrates why one successful connection test or one valid state reader cannot
establish the event-history and isolation promises of other readers.

These are intentionally prepared configuration cases following documented MQTT
behavior. Their elapsed times are observations of this workload, not engineering
time savings or a general detection rate. They do not test power loss or exhaust
broker schedules. The native driver includes this workload, but native acceptance
must be established separately from the Linux CI results.

The expected behavior follows the official
[subscriber options](https://mosquitto.org/man/mosquitto_sub-1.html) and
[persistence configuration](https://mosquitto.org/man/mosquitto-conf-5.html).
For the schema and other applications, see
[recovery contracts](../../docs/recovery-contracts.md).
