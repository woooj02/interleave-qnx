# Recovery contracts

A restarted service can deliver a buffered value correctly for a state reader
and incorrectly for a receiver expecting only new events. A process-health
check cannot decide which behavior the product requires. Interleave can check
publisher and receiver observations against an explicit data contract, without
an application-specific Python checker.

This is separate from the frozen example contracts. It checks one finite
observation window, or rechecks a retained native search campaign; it does not
itself execute QNX or explore additional schedules.

## Select the intended semantics

| Semantics | Meaning |
| --- | --- |
| `fresh-events` | Deliver only versions above the publisher's session fence. Declare delivery and ordering requirements explicitly. |
| `latest-state` | A retained value at the session fence is permitted. Coalescing and repeated reads are permitted, versions cannot decrease, and the final committed state must be observed. |
| `buffered-events` | Resume from an explicitly supplied source-instance/sequence cursor. Retained events after that cursor may be required, rather than treated as stale. |

For event streams, `delivery` is `at-most-once`, `at-least-once` or
`exactly-once`; `ordering` is `in-order` or `any-order`. These are application
requirements, not guarantees inferred from a middleware name. Do not change
the chosen contract merely to make a failing execution pass.

For example, a stream that requires every new event once and in order:

```json
{
  "schema_version": 1,
  "kind": "recovery-contract",
  "flows": [{
    "stream": "samples", "consumer": "reader",
    "semantics": "fresh-events",
    "delivery": "exactly-once", "ordering": "in-order"
  }]
}
```

## Supply independent observations

The observation document has `schema_version: 1`,
`kind: "recovery-observation"`, and two sections:

- `publisher`: `complete`, `publications`, and `sessions`. Each publication
  records `stream`, `source_instance`, `sequence`, and `value`. Each session
  records `stream`, `consumer`, `session`, `source_instance`, and `watermark`.
- `consumer`: `complete` and `deliveries`. Each delivery records `stream`,
  `consumer`, `session`, `source_instance`, `sequence`, and the value actually
  received.

The publisher establishes the boundary; a gateway's claim about freshness is
not the boundary oracle. A null exact watermark means before the first commit.
Use source-instance IDs to distinguish a new producer from an old incarnation
that reused its sequence numbers. Values are compared using type-preserving,
canonical finite JSON; integers and booleans do not compare equal.

Version 1 assesses one session per stream/consumer window. Capture all relevant
retained candidates and publication commits in that window. `complete: true`
means the observer covered the completed test window, including receiver drain
after the input workload; it is not equivalent to a live PID or an idle pause.
If an observer is incomplete, the tool can still identify an already-observed
violation, but cannot issue a clean result. Unconfigured flows are inconclusive.
Empty receiver traces cannot establish recovery progress.

```sh
interleave recovery-check runs/observations.json --contract contracts/live-events.json \
  --output runs/recovery-result
```

The result is `recovery.json`: 0 = clean in the supplied window, 1 = observed
contract violation, 2 = incomplete, ambiguous or invalid. Use a fresh output
directory. Input documents remain unchanged.

## Asynchronous registration and uncertain fences

If registration has no observable single linearization point, replace a
session's `watermark` with `"fence": {"lower": 9, "upper": 11}`. These are
publisher-sequence bounds backed by observations. Do not derive them from
unsynchronized wall clocks. A null lower bound permits the before-first cut;
a null upper bound means no tighter bound than the completed publisher ledger.

The checker asks whether every, some, or none of the declared fences explain
the receiver history. Some consistent fences give an **inconclusive** result,
not an automatically accepted boundary. A failure can also require combining
two observations: delivering sequence 10 requires a fence before 10, while
omitting required sequence 11 requires a fence at or after 11. No single fence
can satisfy both. The report retains that two-fact contradiction.

## Check an unrelated receiver's recovery isolation

Add `"isolated": true` to a flow and supply a matched `--reference` window:

```sh
interleave recovery-check runs/after-restart.json --reference runs/reference.json \
  --contract contracts/isolated-streams.json --output runs/isolation-result
```

This is a strong, explicit requirement: recovery must preserve that receiver's
publisher-incarnation binding, subscription cutoff, and semantic output for
the same publisher inputs. Opaque receiver session tokens may differ between
independent runs. A changed publisher input ledger makes the comparison
inconclusive; a bad reference cannot validate a repair.

An unaffected receiver can appear locally correct after resetting its cutoff:
it now requests only samples after 11 and receives 12, whereas its original
subscription after 9 required 10, 11 and 12. The matched check exposes the
changed cutoff instead of accepting that smaller workload as isolation.

The output projection follows the selected semantics. Latest-state coalescing
and repeated reads compare by terminal state. At-least-once event repeats are
deduplicated; any-order streams compare without imposing an order. At-most-once
streams can legitimately deliver different subsets, so their isolation check
enforces the subscription cutoff rather than demanding equal subsets.
Overlapping uncertain fences do not establish that the original cutoff survived.

This is a relation over supplied test windows, not automatic attribution of
every difference to a particular fault. Use an unchanged, controlled input
workload and independent observers in a finite recovery experiment.
The same strong relation can express an explicit requirement to preserve a
logical subscription across receiver recovery. A product that intentionally
creates a new subscription must not be assessed against that stronger promise.
The [durable MQTT experiment](../examples/mqtt/README.md#recover-queued-events-and-preserve-subscription-context)
demonstrates a real reset that passes its new local contract but fails the
separately declared continuity requirement, followed by a preserved-session
repair against the same publisher inputs.

## Reuse native QNX observations

```sh
interleave recovery-export runs/qnx/gateway-faulty/report.json --trial failure \
  --output runs/native-observation.json
interleave recovery-check runs/native-observation.json --contract contracts/live-events.json \
  --output runs/native-semantic-check
```

Export first audits the retained native campaign. Select `failure`, `reduced`,
`passing`, or a positive search-trial number. The export projects the final
gateway session, preserves input hashes and QNX target identity, and uses the
publisher's committed-sample ledger and separate consumer observer. Earlier
setup sessions are outside that projection. This analyzes stored QNX data;
it is not a new target execution or proof that supplied records are authentic.

To check a declared policy over every executed search trial, rather than just
the selected witness:

```sh
interleave recovery-campaign runs/qnx/gateway-fixed/report.json \
  --contract contracts/live-events.json --output runs/rechecked-search
```

This reuses the audited native search domain and retains each trial's result.
A complete native frontier with all windows passing can be clean for that
recorded scope. If the original search stopped at a failure, a more permissive
contract still yields **inconclusive** when its observed windows pass: the
unexplored orders did not disappear. A definite observed violation remains
useful in either case. Neither command runs new schedules or replays a newly
chosen predicate. Existing replay counts belong to their original predicate.

For an independently maintained service example, see
[Mosquitto recovery](../examples/mqtt/README.md). It checks real broker output
through these same contracts without modifying the broker.

## Problem evidence and prior art

The [S-CORE subscription report](https://github.com/eclipse-score/communication/issues/1429)
describes normal traffic working and retained samples arriving after startup
or restart, while asking which first-subscription semantics are intended.
The [registration discussion](https://github.com/eclipse-score/communication/issues/1488)
also distinguishes weak asynchronous notification ordering from a synchronous
registration guarantee. These reports motivate explicit contracts and evidence
for a boundary; they are not discoveries made by this project.

Semantic checking and event-based concurrency testing have established prior
art, including [D3S](https://www.microsoft.com/en-us/research/wp-content/uploads/2008/02/d3s_nsdi08.pdf)
and [IMUnit](https://mir.cs.illinois.edu/marinov/publications/JagannathETAL11IMUnit.pdf).
The contribution here is a reusable recovery-contract workflow connected to
QNX's native recovery observations, with explicit data semantics and uncertain
publisher fences. It is not a claim to have invented semantic testing.
