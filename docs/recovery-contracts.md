# Recovery contracts

A restarted service can deliver a buffered value correctly for a state reader
and incorrectly for a receiver expecting only new events. A process-health
check cannot decide which behavior the product requires. Interleave can check
publisher and receiver observations against an explicit data contract, without
an application-specific Python checker.

This is separate from the frozen example contracts. `recovery-check` and
`recovery-campaign` analyze supplied records. The optional
`run --recovery-contract` path uses the same policies **during live process
search**, then supports the usual reduce, replay, audit and compare commands.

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

## Check a repair in another service

An application can emit these publisher and receiver records without adopting
the gateway harness. Compare two completed windows under one contract:

```sh
interleave recovery-compare observations/before.json observations/candidate.json \
  --contract contracts/live-events.json --output runs/service-repair
```

The command preserves the original documents and checks matching publisher
traffic, source bindings and relevant session fences. A buffered-event cursor
or an explicit isolation reference fixes its own logical boundary. Moving a
fresh-event fence otherwise makes the comparison inconclusive. Use `--reference`
for a contract that explicitly requires isolation.

Exit 0 means a baseline violation followed by a clean **observed candidate
window**; 1 means the candidate still violates the contract; 2 means incomplete,
incompatible or ambiguous evidence, or a baseline without a failure. This is
finite service evidence, not bounded schedule coverage or new target execution.
The unchanged [MQTT broker experiment](../examples/mqtt/README.md) exercises
this public command after changing actual receiver behavior.

Open `runs/service-repair/review/index.html` for the offline service view. It
shows the original receiver observations, candidate data, declared policy and
raw evidence. Its labels distinguish an observed repair, an unfixed candidate
and incompatible inputs. It does not show search/replay controls or imply that
two finite windows exhausted a scheduling domain. The original JSON bytes and
uint64 sequence values are preserved alongside the view.

## Search and verify a repair with a declared policy

After building the process examples using the repository's quickstart:

```sh
interleave verify campaigns/gateway_faulty.yaml campaigns/gateway_fixed.yaml \
  --recovery-contract examples/recovery-contracts/fresh-samples.json --output runs/contract-check
```

`verify` performs search/reduction, replay, candidate search, comparison and
offline review export under one captured policy/reference. `--runs` defaults
to 20. All requested attempts must reproduce before it checks the candidate.
It exits 0 for a confirmed bounded repair, 1 when the candidate still violates
the contract, and 2 for incomplete work, a baseline without a failure, changed
inputs or an error. Read `verification.json` and the per-stage logs after a stop;
completed and partial execution records are preserved. Use a fresh output path.
The command requires an existing process build or QNX deployment and does not
install software, start a guest or open a browser.

For separate control of each stage:

```sh
interleave run campaigns/gateway_faulty.yaml \
  --recovery-contract examples/recovery-contracts/fresh-samples.json --output runs/data-before
interleave replay runs/data-before/witness.json
interleave run campaigns/gateway_fixed.yaml \
  --recovery-contract examples/recovery-contracts/fresh-samples.json --output runs/data-after
interleave compare runs/data-before/report.json runs/data-after/report.json \
  --output runs/data-comparison
```

The policy now participates in each real execution's outcome and therefore
guides the search. It is not selected after seeing a favorable trace. The
default command above uses **Linux processes**. For an existing QNX deployment,
use the same build/target/remote-directory options as the native harness guide;
the backend checks actual target identity. This optional live semantic path is
host-tested; the older native baseline results do not establish its execution
on QNX. No SDK is installed or guest launched by these commands automatically.

The current live mapping covers the **final gateway session**, its publisher
ledger and separate consumer observer, using the existing gateway process
observation interface. It does not make an arbitrary uninstrumented service
controllable. Other applications must implement that interface or use supplied
observation windows. Earlier setup-session deliveries remain outside this
projection; the frozen default contracts remain unchanged.

`fresh-samples.json` permits coalescing but forbids duplicate or pre-boundary
delivery and requires observed progress. `all-fresh-events.json` additionally
requires every post-boundary event exactly once. That stronger promise can fail
without a restart when a sampler legitimately coalesces intermediate events.
Choose based on the application, before the run; these are different contracts,
not interchangeable fixes.

Search exits 0 for a complete bounded-clean scope, 1 for a counterexample,
2 for an incomplete/uncertain execution. An uncertain observer or reference
stops search rather than becoming a passing order. A k=0 failure reports the
necessity gate as failed; optional stronger policies do not inherit the frozen
examples' k=1 gate.

The generated witness pins the policy, optional matched reference, projection,
checker sources, executable and forcing decisions. `replay` measures the same
receiver/rule across 20 fresh attempts by default. It refuses changed context
and preserves prior results. The reducer re-executes candidates and tests fault
removal; reports distinguish forced constraints from executed grants. A shorter
constraint list does not imply a shorter execution, and fault removal may leave
further minimality unchecked.

Direct pre-fence delivery and missing required events have different predicates.
The more general inconsistent-fence explanation remains available, but reduction
cannot trade a directly observed stale delivery for an unrelated missing-event
failure on the same stream.

`audit` reconstructs outcomes, prefix coverage, reductions and any replay stored
beside the report using the pinned policy. `compare` requires matching policy,
reference, projection, bounds, fault domain and platform, and audited evidence.
A candidate passes the repair gate only if the baseline contains a violation
and the candidate exhausts its declared scope. Two passing reports cannot
establish a repair. Context hashes detect mismatches; they are not signatures
authenticating the machine that produced the files.

Comparison also reconstructs the publisher's input ledger from the actual
trials. Version 1 requires one fixed matching set of stream, source-instance,
sequence and payload records across discovery, reduction, replay and candidate
search. It does not silently normalize changed source IDs or varying input
workloads. Exercise other input sets as separate campaigns; differing sets make
the repair comparison inconclusive rather than establishing a fix.

## Inspect a contract-guided result

The workbench produced by `verify` is a self-contained local file with no
target connection or external web assets. It separates the selected product
promise from the captured data and shows search scope, reduction, replay and
candidate results. Missing replay evidence is labeled unrecorded. An unfinished
candidate is shown as incomplete rather than repaired.

To export an existing matching pair yourself:

```sh
interleave review runs/data-before/report.json --candidate runs/data-after/report.json \
  --output runs/contract-review
```

The exporter audits both inputs, verifies the same policy and publisher workload,
and preserves the raw bytes in the local snapshot. It refuses an existing
nonempty output. Open `runs/contract-review/index.html` locally; its timeline
controls inspect recorded grants. The original acceptance-bundle review remains
available without `--candidate`.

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
