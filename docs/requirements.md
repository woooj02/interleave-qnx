# Interleave requirements

Status: implementation baseline, 22 November 2026. Author: Aryan Neopane.

## Purpose and user

Interleave finds startup and partial-restart ordering failures in instrumented
QNX 8 applications. The first user is an embedded integration engineer who
needs a repeatable failure and a regression test before releasing a system.
The product searches declared checkpoint orders, checks application contracts,
reduces unnecessary ordering constraints, replays the failure, and compares a
repair under the same campaign.

The required cases are a report-inspired gateway activation race and a reduced
benchmark compiling pinned S-CORE registry source. General C++ verification,
whole-kernel replay, hardware control, and full LoLa integration are outside
the initial required scope.

## Requirements

### Inputs and trust boundaries

- **REQ-001 Campaigns:** accept a versioned campaign with a scenario, faulty or
  repaired variant, preemption/depth/restart/trial/time limits, and contract.
  Reject unknown fields and unsupported values instead of silently ignoring them.
- **REQ-002 Identity:** identify a trial, actor incarnation, checkpoint occurrence,
  source instance, and gateway session explicitly. Preserve QNX receive IDs as
  full-width `rcvid_t` in native code.
- **REQ-003 Freshness:** a publisher captures `(source_instance, W)` atomically,
  where W is its highest fully committed sequence. A sample is fresh for that
  session exactly when the instance matches and its sequence is greater than W.
  Publication and capture share the publisher's synchronization domain. A sample
  committed after capture but before the reply is fresh; one committed before
  capture remains historical even if delivered later.
- **REQ-004 Oracle:** the host receives the watermark and publication records
  directly from publisher checkpoints. The oracle is independent of the gateway,
  not of the publisher. Check consumer payloads against those records. Missing or
  inconsistent oracle evidence makes the trial inconclusive, not a gateway bug.
- **REQ-005 Progress:** a repaired fresh-data scenario must deliver at least one
  accepted post-boundary sample. Dropping every sample must fail the contract.

### Scheduling and search

- **REQ-010 Checkpoints:** control declared actor boundaries without embedding a
  known failing order in the scenario. Every run records enabled actors, chosen
  actors, checkpoint names, and the scheduling decisions actually executed.
- **REQ-011 Native control:** on QNX, actor threads block in `MsgSend` to a local
  coordinator. The coordinator retains `rcvid_t` and grants progress with
  `MsgReply`. Test timeout, stale actor, coordinator-death, and abort behavior.
- **REQ-012 Preemption:** count switching away from an actor that can continue
  under application semantics. Switching from a finished actor or an actor on a
  declared application dependency is nonpreempting. Checkpoint-induced waiting
  does not itself make the application actor blocked.
- **REQ-013 Bounds:** explore k = 0, then 1, then 2 by default. Keep checkpoint
  depth, restart count, trial count, and wall time as separate limits. Two is a
  configurable starting bound, not a completeness guarantee.
- **REQ-014 Search necessity:** both required faulty cases must pass the normal
  baseline and their complete bounded k = 0 search. The first failure must be
  discovered at k = 1 or 2. A claim of first failure at 2 requires completion of
  the k = 1 search. Preserve failures found at k = 0 and mark this gate failed.
- **REQ-015 Honesty:** report complete lower-bound searches, incomplete searches,
  attempted trials, valid completed orders, and first failing trial separately.
  Print a total denominator only when established for the declared scenario.
- **REQ-016 Local execution:** eventually send an entire trial manifest over a
  persistent SSH transport. The target coordinator executes its decision prefix
  and completion policy locally and returns observations as a batch. Do not put
  one host network round trip on each checkpoint.
- **REQ-017 Isolation:** reset process/scenario state between trials; never reuse
  a dead actor's pending control request for its replacement. A controller stall,
  unsupported block, or invalid schedule is inconclusive rather than a clean run.

### Required cases

- **REQ-020 Gateway defect:** after a gateway restarts, its activation thread
  exposes session readiness before installing the session's forwarding cursor.
  A forwarding thread can run in that gap and accept a retained historical
  slot as fresh. Synchronize the individual state accesses so the defect is an
  ordering error, not undefined C++ behavior.
- **REQ-021 Gateway repair:** install source identity and cursor before exposing
  readiness in one synchronized transition. Both variants use the same coherent
  publisher boundary and preserve source metadata. A new gateway identity must
  not relabel a retained slot as fresh.
- **REQ-022 External benchmark:** compile unmodified registry files from S-CORE
  before revision `6fa4cceaa6bfc2ff981362eea8d59b12aab10b11` and repaired revision
  `5b1901a90eff7ede68a7358bbcdcdd60b40e2ca2`. Preserve hashes and licenses. Explicitly
  label the service-ID/assertion adapters and reduced transaction-log/executor
  harness; this is not the full LoLa runtime or a newly discovered upstream bug.
- **REQ-023 Native milestone:** build the reduced benchmark with q++ for QNX 8
  x86_64/QEMU, discover the bad order there, replay it, and check the repaired
  comparison. Host results do not satisfy this requirement.
- **REQ-024 Target pipeline:** the final native gateway case uses separate
  publisher, gateway, and consumer processes with QNX IPC and shared memory.
  A threaded host scenario is an implementation milestone, not that pipeline.

### Witnesses and reports

- **REQ-030 Witness:** persist a versioned replay file with scenario, variant,
  bounds, actor choices/constraints, expected failure predicate, source manifest,
  and observed execution platform. Invalid replay constraints fail explicitly.
- **REQ-031 Reduction:** remove constraints/fault actions only after rerunning
  the candidate and observing the same failure predicate. Report executed grant,
  constraint, and restart counts before and after. Unconstrained grants still
  count as executed. An unchanged result is "no verified reduction".
- **REQ-032 Comparison:** compare matching scenario, contract, and bounds. The
  repaired revision must satisfy safety and progress under the same campaign.
- **REQ-033 Interface:** provide `run`, `replay`, and comparison commands, plus a
  self-contained HTML report with actor lanes, the violated rule, instance and
  sequence evidence, actual reduction counts, and before/after outcomes.
- **REQ-034 Evidence:** preserve raw observations and target trace references.
  A kernel trace corroborates an execution; it does not establish exhaustive
  coverage or unchanged production timing.
- **REQ-035 Performance:** measure end-to-end native trial cost early, including
  reset and collection, and retain count, p50, p95, timeout rate, and configuration.
  Calibrate the search budget from observations rather than an assumed rate.
- **REQ-036 Demonstration:** open with stale data accepted as fresh while process
  health stays green, labeled as replay of a discovered execution. Then show the
  zero-preemption gate, discovery, reduction, native replay, and repaired result.

### Repository and publication

- **REQ-040 Privacy:** keep credentials, personal contact information, home paths,
  machine identifiers, SDK files, local environment files, and raw run artifacts
  outside tracked source. Public authorship is Aryan Neopane, GitHub `woooj02`.
- **REQ-041 Provenance:** original source is MIT licensed. Third-party files keep
  their own licenses and notices and are fetched at checked revisions/hashes.
- **REQ-042 Status:** documentation distinguishes host execution, native source
  prepared but untested, and verified target results. Do not infer QNX execution
  from source presence or a Linux test pass.

## Acceptance milestones

1. Host search executes compiled scenarios, completes bounded k = 0, discovers
   both faulty orders at k = 1 or 2, and confirms the repaired variants.
2. Witness replay and reduction preserve the violation without inventing smaller
   execution counts; a report explains the observed sequence and contract.
3. A native checkpoint probe builds/runs on QNX and validates control/abort rules.
4. Both external registry revisions execute and are searched on QNX.
5. The separate-process native pipeline reproduces the gateway defect and repair.
6. A fresh checkout reproduces documented results with stated prerequisites;
   target evidence and the final demonstration satisfy the requirements above.

Milestones 1–2 are host foundations. Milestones 3–5 remain native acceptance work
until target execution is recorded. The stale COIDDEATH scenario, full LoLa,
optional dynamic interception, and optional AI explanation are later additions.

## Evidence motivating the cases

- [Confirmed S-CORE rollback ordering fix](https://github.com/eclipse-score/communication/pull/1553).
- [Historical gateway payload failure after restart](https://github.com/eclipse-score/inc_someip_gateway/issues/365).
- [Reported retained samples after subscription](https://github.com/eclipse-score/communication/issues/1429).
- [QNX receive IDs and migration](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.qnxsdp.migration/topic/kernel.html).
- [QNX MsgSend](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/m/msgsend.html).
- [QNX MsgReply](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/m/msgreply.html).

