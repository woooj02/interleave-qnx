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

The expected behavior follows the official
[subscriber options](https://mosquitto.org/man/mosquitto_sub-1.html) and
[persistence configuration](https://mosquitto.org/man/mosquitto-conf-5.html).
For the schema and other applications, see
[recovery contracts](../../docs/recovery-contracts.md).
