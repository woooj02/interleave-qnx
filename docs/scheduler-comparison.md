# Controlled scheduler comparison

`compare-schedulers` measures three policies against the same instrumented
application, binary fingerprint, contract checker, maximum preemption cap,
restart-placement domain, checkpoint depth, trial timeout and discovery budget.
It provides an explicit baseline for claims about this workload. It does not
benchmark an uncontrolled OS scheduler or reproduce a production stress test.

Random schedulers have been competitive in prior empirical concurrency-testing
research, including the authors' [2014 schedule-bounding study](https://www.doc.ic.ac.uk/~afd/papers/2014/PPoPP.pdf).
That motivates measuring a random baseline rather than assuming an advantage
for bounded enumeration. Our capped sampler and two reduced cases are a
different experiment; the paper's numerical results are not reused here.

## Policies and matched budgets

| Policy | Actor choice | Restart placement | Coverage claim |
| --- | --- | --- | --- |
| normal | Continue the enabled previous actor, otherwise lowest enabled ID | Rotate the declared domain across trials | Observed executions only |
| random | Uniform eligible actor under the same preemption cap, using portable SplitMix64 and rejection sampling | Seeded uniform choice from the same domain | Observed executions only |
| bounded | Existing iterative prefix search, k=0 through the configured cap | Enumerate the complete domain at each bound | Complete only when the declared frontiers are exhausted |

Random means uniform choices at a decision, not uniform complete schedules.
Forced choices also consume the recorded random stream. Seeds, input manifests,
eligible actors, chosen actors, preemption costs and restart actions are kept in
every journal. The native controller runs the complete seeded trial locally on
QNX with the same MsgSend/MsgReply control transport. The default search API and
its zero-preemption acceptance gates are unchanged.

Each method stops on its first violation, an inconclusive execution, or the
same configured trial/time ceiling. Bounded enumeration can finish its whole
scope earlier. The ceiling is matched; stopping early does not pad a successful
run with extra trials. Post-discovery witness reduction is retained separately
and excluded from discovery trial counts and discovery latency. This compares
the search phase, not total report generation or human debugging time.

The default 24 repetitions cycle all six method orders four times to reduce
order effects. Other repetition counts can leave that cycle incomplete.
Three normal k=0 warm-ups are retained before measurement, with their actual
observations. Each trial gets fresh process/shared-memory state, using the same
persistent transport. Balanced order does not remove every cache, host-load or
virtual-machine effect; timing remains an observation of the recorded setup.

## Run and audit

```sh
interleave compare-schedulers campaigns/registry_faulty.yaml \
  --repeats 24 --trials 64 --seed 0 --output runs/registry-schedulers
interleave audit-schedulers runs/registry-schedulers/report.json
# Compare two independently recorded studies with matching source/configuration:
python tools/compare_scheduler_projections.py \
  runs/registry-host/report.json runs/registry-native/report.json \
  --output runs/registry-projection-comparison.json
```

For actual QNX execution, use the existing private target workflow:

```sh
interleave --build-dir build-qnx --target your-qnx-alias \
  --remote-dir /tmp/interleave/release-YOUR_RELEASE compare-schedulers \
  campaigns/registry_faulty.yaml --repeats 24 --trials 64 --seed 0 \
  --output runs/registry-native-schedulers
```

Use the versioned directory returned by `deploy`. An older runner without the
sampler capability is rejected. The optional uint64 `sampling_seed` cannot be
combined with explicit ordering constraints. A sampling result records its
different policy name; it cannot silently impersonate the normal completion
policy. Explicitly replaying its complete actor constraints through the ordinary
backend is separately regression-tested.

A new output directory is required. The tool preserves:

- `report.json` and `report.html`: matched configuration, target provenance,
  method order, every method-run summary and aggregate denominators.
- `warmup.jsonl`: all warm-up observations.
- `repeat-NNN/METHOD/trials.jsonl`: every discovery attempt, plus separately
  labeled reduction reruns for bounded failures.
- Bounded campaign reports and witnesses, checked against the existing frontier
  and reduction audit.
- `audit.json`: a separate reconstruction of policies, outcomes, coverage and
  summaries from retained observations.

The audit checks the PRNG choices against the seed, actual preemption costs,
matched identity and budgets, search-prefix frontiers, reductions, censored
outcomes and timing denominators. File changes between repeated reads are
rejected. It checks internal consistency, not the trustworthiness of a machine
that supplied the records. Invalid or missing evidence exits 2. Successful
measurement exits 0 even if the application violated its contract; an
inconclusive execution exits 2. A budget-censored search remains explicitly
inconclusive about the application while its recorded experiment can be valid.

## Read the results

`discovery_rate` includes every repetition. The conditional median
`first_failure_trials_p50_when_found` uses only runs that discovered a violation;
it is null when none did. `no_discovery_runs` and every individual first-hit
value remain alongside it. Elapsed medians use all method runs, including
no-discovery runs, and are labeled accordingly. These populations must not be
silently mixed into a speedup claim.

## Recorded v1 experiment

The [validation receipt](scheduler-validation.json) pins the tested source and
records the actual Linux and QNX 8 results. The protocol used all four existing
faulty/repaired cases, 24 repetitions, seed 0, a ceiling of 64 discovery trials
per method, and all six method orders equally. No workload or seed was changed
after inspecting these results. Raw journals, observations and separate audits
remain local under `runs/scheduler-host-v1/` and `runs/scheduler-qnx-v1/`.

| Faulty workload | Normal discoveries | Random discoveries | Bounded discoveries | Random median first-hit trials | Bounded median first-hit trials |
| --- | --- | --- | --- | --- | --- |
| Gateway | 0/24 | 24/24 | 24/24 | 1 | 8 |
| Registry | 0/24 | 24/24 | 24/24 | 3 | 5 |

Those discovery counts and trial medians agree on Linux and QNX. Random sampling
also has a lower observed median discovery latency on these two small cases.
This result does not support a claim that bounded search discovers these bugs
faster than the capped random baseline. It does not establish a comparison with
uncontrolled OS stress testing or predict results on another application.

For the repaired gateway, bounded search completes its declared scope in all
24 repetitions: 45 trials and 25 distinct checkpoint orders per repetition.
Random sampling observes 19–23 distinct orders in 64 trials. For the repaired
registry, bounded search completes in all 24 repetitions: 22 trials and 14
distinct orders; random sampling observes 11–14 in 64 trials. Sampling results
retain their observed-outcome label, including when all known orders happen to
be sampled. The bounded receipt separately reconstructs the complete search
frontiers and fault domain.

Across the two platforms, all 11,871 retained discovery/reduction trials have
matching logical inputs, checkpoint decisions, declared fault actions and
application observations. This comparison excludes timing, PIDs and receive
handles. It demonstrates conformance of the recorded checkpoint projection,
without claiming identical operating-system or hardware timing.

On repaired workloads, absence of a sampled violation is not a complete bounded
result. Unique observed orders and repeated orders help inspect what the
sampler actually exercised. They do not imply coverage of every QNX kernel
schedule or application behavior outside the declared checkpoints. Preserve
unfavorable baseline results and test both faulty and repaired cases.
