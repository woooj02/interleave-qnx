# QNX resource-manager notification case

A sensor driver on QNX is usually a **resource manager**: a process that owns a
path such as `/dev/imu`, answers `read()` and `write()` as messages, and tells
waiting clients that data has arrived by delivering their **pulse** through
`ionotify()`. This case checks one notification rule of such a driver:

> A reader that arms for input must learn about input that is already waiting,
> as well as input that arrives later.

## Processes

| Process | Role | Interleave actor |
| --- | --- | --- |
| `imu-resmgr` | Single-threaded resource manager (`dispatch_*`, `iofunc_*`) at a per-trial `/dev/interleave-imu-…` path. Implements `io_read`, `io_write`, `io_notify` and `io_close_ocb`; triggers armed clients with `iofunc_notify_trigger`. | No: it serves every message as it arrives |
| `imu-publisher` | Opens the device and writes one IMU reading. | 0 |
| `imu-reader` | Non-blocking `read()`; if empty, `ionotify(_NOTIFY_ACTION_POLLARM, _NOTIFY_COND_INPUT)` with its own pulse, registered with `MsgRegisterEvent`; then waits for that pulse. | 1 |

Interleave pauses the publisher and reader at four checkpoints
(`imu_publisher.before_write`, `imu_reader.before_read`, `imu_reader.before_arm`,
`imu_reader.before_wait`) with QNX `MsgSend`/`MsgReply`. The resource manager and
every message between the processes are ordinary QNX kernel traffic.

The wait checkpoint is enabled only after the manager has triggered a pulse, or
after the publisher has finished. Once the publisher has finished, no later
write can trigger a pulse, so the reader polls its channel instead of blocking:
an empty channel at that point is a wait that would never end.

## The fault and the repair

| Revision | `io_notify` |
| --- | --- |
| Faulty (`interleave-notify-before`) | Arms the client and reports only `_NOTIFY_COND_OUTPUT`. It omits the check for an unread reading. |
| Repaired (`interleave-notify-after`) | Also reports `_NOTIFY_COND_INPUT` when an unread reading exists, so `POLLARM` returns ready instead of arming. |

The failing order is: the reader's `read()` finds nothing, the publisher writes,
then the reader arms. Nobody was armed when the write arrived, so no pulse was
sent, and the faulty arm reports nothing ready. In the normal order (publisher
first, or reader armed before the write) the reading is delivered.

The `notified-delivery` contract records the reader's outcome (`read_first`,
`ready_on_arm`, `pulse` or `lost`) with the manager's own counters, and checks
that the two agree before judging. `lost` is a violation; so is a delivered
reading that differs from the published one.

## Run it

QNX 8 x86_64 only. Build with the QNX toolchain as in the main README; the
deployment stages `interleave-notify-before` and `-after` with the other runners.

```sh
interleave --build-dir build-qnx --target interleave-native --remote-dir "$RELEASE" \
  run campaigns/notify_faulty.yaml --output runs/notify-faulty --progress
interleave --build-dir build-qnx --target interleave-native --remote-dir "$RELEASE" \
  replay runs/notify-faulty/witness.json --runs 20 --output runs/notify-replay --progress
interleave --build-dir build-qnx --target interleave-native --remote-dir "$RELEASE" \
  run campaigns/notify_fixed.yaml --output runs/notify-fixed --progress
interleave compare runs/notify-faulty/report.json runs/notify-fixed/report.json --output runs/notify-comparison
```

## Scope

This is an owned, reduced driver written for this case, not a third-party
driver or a new discovery: forgetting the readiness check in `io_notify` is a
known resource-manager mistake. One reading, one reader, one manager thread.
Multi-threaded resource managers, `select()`/`poll()` wrappers, blocking reads,
unblock handling, and timing are outside this case.

## Results

QNX 8.0.0 x86_64, one QEMU guest boot with one CPU, public `deploy`, `run`,
`replay`, `compare` and `audit` commands, default completion policy.

| Check | Observation |
| --- | --- |
| Normal order | Both k=0 trials delivered the reading |
| Search | Fails on trial 5 at k=1: `read` empty → publisher `write` → reader arms; outcome `lost` |
| Reduction | 4 forced choices → 2 |
| Replay | 20/20 |
| Repaired search | 8 trials, k=0–2 clean; outcomes `read_first` 3, `pulse` 3, `ready_on_arm` 2 |
| Comparison and audit | Both exit 0 |

In the failing trial the manager recorded one write before the arm, no input
reported at the arm, no pulse, and the reading still unread at the end.

The first native run of this case failed in both revisions. The driver passed
the trigger macro a zero transition flag, so a reader that armed before the
write was never pulsed. The checker reported that run as a lost notification;
the driver was corrected and both revisions were rerun. That first run is kept
in the private run log and is not counted as a result.
