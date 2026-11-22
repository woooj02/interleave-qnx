# Interleave requirements

Status: frozen implementation baseline, 22 November 2026. Author: Aryan Neopane.

Requirements, scope, and milestones are frozen. Only the verification matrix
section is maintained as implementation evidence changes; reopen other sections
only at the user's explicit request.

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

The initial built-in contracts cover gateway payload identity, fresh-only history
and fresh-data progress, plus registry preparation and recovery completion.
Gateway readiness is a synchronization precondition. Configurable notification
deadlines, alternative history policies, and general old-resource cleanup
contracts are deferred; they are not implied by the word "contract" below.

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
  `MsgReply`. Control channels omit `_NTO_CHF_UNBLOCK`. Arm monotonic SEND and
  REPLY timeouts with `TimerTimeout` and SIGEV_UNBLOCK (a NULL notify argument).
  On expiry, the kernel releases the sender and `MsgSend` fails with `ETIMEDOUT`;
  the actor must stop rather than execute an ungranted segment. A timeout or a
  later `MsgReply` failure, including `ESRCH`, makes the trial inconclusive and
  triggers abort/cleanup. Never retry a retired receive ID. Bind each pending
  `rcvid_t` record to its trial, actor, incarnation, and checkpoint occurrence;
  retire it on reply, timeout, abort, or actor death, and never carry it into a
  replacement actor. Identity comes from the tagged request, not the numeric
  receive ID alone. Test timeout, stale actor, coordinator-death, and abort
  behavior on the target. This policy follows the QNX references for
  [ChannelCreate](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/c/channelcreate.html),
  [TimerTimeout](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/t/timertimeout.html),
  and [MsgReply](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/m/msgreply.html).
- **REQ-012 Preemption:** count switching away from an actor that can continue
  under application semantics. Switching from a finished actor or an actor on a
  declared application dependency is nonpreempting. Checkpoint-induced waiting
  does not itself make the application actor blocked.
- **REQ-013 Bounds:** explore k = 0, then 1, then 2 by default. Keep checkpoint
  depth, restart count, trial count, and wall time as separate limits. Two is a
  configurable starting bound, not a completeness guarantee. In the final native
  gateway campaign, fault actions (including restart placement) are search
  decisions recorded in the trace, not fixed scenario steps. Declare eligible
  placement checkpoints, enumerate their alternatives, and use the same placement
  domain at every k and for both variants. Fault placement choices do not consume
  the preemption budget; actor switches around them are charged according to
  REQ-012. A fixture that starts after a modeled restart does not satisfy this
  part of the requirement.
- **REQ-014 Search necessity:** both required faulty cases must pass the normal
  baseline and their complete bounded k = 0 search. The first failure must be
  discovered at k = 1 or 2. A claim of first failure at 2 requires completion of
  the k = 1 search. Preserve failures found at k = 0 and mark this gate failed.
- **REQ-015 Honesty:** report complete lower-bound searches, incomplete searches,
  attempted trials, valid completed orders, and first failing trial separately.
  Print a total denominator only when established for the declared scenario.
- **REQ-016 Local execution:** by milestone 4, send an entire trial manifest over
  a persistent SSH transport. The target coordinator executes its decision prefix
  and completion policy locally and returns observations as a batch. Do not put
  one host network round trip on each checkpoint.
- **REQ-017 Isolation:** reset process/scenario state between trials; never reuse
  a dead actor's pending control request for its replacement. A controller stall,
  unsupported block, or invalid schedule is inconclusive rather than a clean run.
- **REQ-018 Completion policy:** after the decision prefix, and at any grant not
  covered by a sparse replay constraint, use the deterministic policy
  `continue_enabled_else_lowest_v1`: continue the previous actor if it remains
  application-enabled; otherwise choose the lowest enabled actor ID. Do not add
  a switch to finish an unconstrained suffix. Record the policy version and
  whether each grant came from a constraint or the completion policy. Persist
  the policy in witnesses and reports; reject incompatible replay policies.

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
  at the faulty revision `6fa4cceaa6bfc2ff981362eea8d59b12aab10b11` and the repaired revision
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
  observed execution platform, runner fingerprint, and completion policy. Invalid
  replay constraints fail explicitly. Replay N fresh trials (default 20), using
  the same failure predicate, and report x/N together with requested, attempted,
  completed, nonreproducing, and inconclusive counts. A different violation does
  not reproduce the witness. Keep timeouts and oracle errors in the attempted
  denominator; retain each attempt's observations. A replay rate is an observation
  about these attempts, not a promise of production determinism.
- **REQ-031 Reduction:** remove constraints/fault actions only after rerunning
  the candidate and observing the same failure predicate. Report executed grant,
  constraint, and restart counts before and after. Unconstrained grants still
  count as executed. An unchanged result is "no verified reduction".
- **REQ-032 Comparison:** compare matching scenario, contract, and bounds. The
  repaired revision must satisfy safety and progress under the same campaign.
- **REQ-033 Interface:** provide `run`, `replay`, and comparison commands, plus a
  self-contained HTML report with actor lanes, the violated rule, instance and
  sequence evidence, actual reduction counts, and before/after outcomes.
  `run` exits 0 for a completed bounded clean search, 1 for a violation, and 2 for
  inconclusive execution or invalid input. `replay` exits 0 only when all N
  attempts reproduce the expected predicate, and 2 otherwise. `compare` exits 0
  for a compatible faulty-to-bounded-clean comparison, 1 if the candidate still
  violates a contract, and 2 for inconclusive or incompatible comparisons.
  `compare` exits 2 if the baseline report contains no recorded violation,
  regardless of the candidate result; this rule takes precedence over exit 1.
- **REQ-034 Evidence:** preserve raw observations and target trace references.
  A kernel trace corroborates an execution; it does not establish exhaustive
  coverage or unchanged production timing. Include the measured replay x/N from
  REQ-030 and per-attempt evidence in any claimed reproduction result.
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
- **REQ-043 Submission acceptance:** by submission, provide a public repository
  with all required source, assets, and reproducible instructions, and an MIT
  license for original code detected in GitHub's About panel. This project's
  repository is created during the November 2–December 15, 2026 submission period;
  that is our provenance choice, not a claim that existing projects are ineligible.
  Instructions state the verified QNX SDP 8.0 version, x86_64 QEMU target, and
  exact q++ variant/commands. Select **Developer Tooling & Host Tools**. The
  description identifies the implemented QNX-specific paths, functions, and
  outputs: checkpoint `MsgSend`, coordinator `MsgReceive`/`MsgReply`, full-width
  `rcvid_t`, and the shared-memory pipeline, with matching target evidence. Do not
  list pending components as demonstrated. Supply a public YouTube video shorter
  than 3:00 showing the functioning intended target. Use no third-party music;
  other third-party trademarks or copyrighted material require permission.
  Repository visibility remains private during development; this is a submission
  gate, not an instruction to publish now. See the [official rules](https://qnx.devpost.com/rules)
  and [QNX evidence instructions](https://qnx.devpost.com/).

## Acceptance milestones

1. Host search executes compiled scenarios, completes bounded k = 0, discovers
   both faulty orders at k = 1 or 2, and confirms the repaired variants.
2. Witness replay and reduction preserve the violation without inventing smaller
   execution counts; a report explains the observed sequence and contract.
3. A native checkpoint probe builds/runs on QNX and validates control/abort rules;
   measure an initial end-to-end native trial, including reset and collection.
4. Both external registry revisions execute and are searched on QNX, with the
   complete-trial SSH transport required by REQ-016.
5. The separate-process native pipeline reproduces the gateway defect and repair.
6. A fresh checkout reproduces documented results with stated prerequisites;
   target evidence and the final demonstration satisfy the requirements above.

Milestones 1–2 are host foundations. Milestones 3–5 remain native acceptance work
until target execution is recorded. **Milestone 3 and the initial native registry
trial run in parallel with 1–2**, with setup/probe work on November 22–23 and
initial throughput measurement on November 23; host completion must not delay
this dependency. The stale COIDDEATH scenario, full LoLa,
optional dynamic interception, and optional AI explanation are later additions.

## Verification matrix

Status refers to evidence currently available, not completion of the requirement
on QNX. Paths below exist unless explicitly marked as a pending artifact. Raw
campaign/replay artifacts are generated under ignored `runs/`, not committed.

Evidence as of commit [35c96209844867818f05e8750069168a1377d530](https://github.com/woooj02/interleave-qnx/commit/35c96209844867818f05e8750069168a1377d530),
22 November 2026. Update the hash and date whenever a status changes, using the
code revision against which the relevant checks were rerun.

| Requirement | Verified by | Current acceptance state |
| --- | --- | --- |
| REQ-001 | `tests/test_engine.py::test_campaign_rejects_unknown_or_invalid_options`; `Campaign.from_dict` | Partial: supported fields are strict; selectable contracts and restart bounds remain pending. |
| REQ-002 | `native/qnx/checkpoint.h`; `native/qnx/checkpoint_probe.c`; pending native identity/width trace | Partial: native types prepared; incarnation/occurrence acceptance unverified. |
| REQ-003 | `tests/test_engine.py::test_freshness_is_strict_and_payload_oracle_is_separate`; pending concurrent publisher-capture trace | Partial: host classification tested; atomic native handshake edge cases pending. |
| REQ-004 | `tests/test_engine.py::test_missing_publisher_boundary_record_is_an_oracle_error`; `src/interleave/contracts.py` | Partial: publisher-side host ledger tested; native direct collection pending. |
| REQ-005 | `tests/test_engine.py::test_freshness_is_strict_and_payload_oracle_is_separate`; `test_repaired_compiled_case_passes_complete_declared_search` | Host verified, native progress pending. |
| REQ-010 | `tests/test_engine.py::test_search_finds_failure_only_after_complete_zero_bound`; raw `report.json` decisions | Host checkpoint search verified; native fault actions pending. |
| REQ-011 | `native/qnx/checkpoint.c::interleave_checkpoint`; `native/qnx/checkpoint_probe.c`; pending native abort/timeout test outputs | Source only; target control and failure paths unverified. |
| REQ-012 | `tests/test_engine.py::test_registry_coverage_matches_independent_combinatorial_count`; per-decision `preemptions` | Host verified against independent order enumeration. |
| REQ-013 | `tests/test_engine.py::test_budget_exhaustion_does_not_establish_a_clean_lower_bound`; `test_depth_limit_is_inconclusive_not_contract_success`; pending native fault-decision trace | Partial: host bounds tested; restart placement search not implemented. |
| REQ-014 | `tests/test_engine.py::test_search_finds_failure_only_after_complete_zero_bound`; `report.json` → `search_necessity_gate`, `levels` | Host gate verified for both cases; native gate pending. |
| REQ-015 | `tests/test_engine.py::test_registry_coverage_matches_independent_combinatorial_count`; budget/depth tests; `report.json` → `levels` | Host counts and incomplete results tested; native/fault coverage pending. |
| REQ-016 | Pending milestone-4 SSH manifest/result capture and transport test | Not implemented. |
| REQ-017 | `LocalBackend.run` starts a fresh compiled process; `tests/test_engine.py::test_invalid_schedule_is_not_a_clean_execution`; pending native death/abort evidence | Partial: host reset/error paths; native incarnation isolation pending. |
| REQ-018 | `tests/test_engine.py::test_completion_policy_has_stable_recorded_orders`; `tests/test_replay.py::test_replay_rejects_changed_runner_or_policy_before_execution` | Host completion policy, per-grant origin, and replay compatibility tested; native pending. |
| REQ-020 | `native/host/trial.cpp::gateway_case`; gateway parameter of `test_search_finds_failure_only_after_complete_zero_bound` | Host activation race verified after a modeled restart; native searched restart pending. |
| REQ-021 | Gateway parameter of `tests/test_engine.py::test_repaired_compiled_case_passes_complete_declared_search` | Host repair/progress verified; native synchronized initialization pending. |
| REQ-022 | `benchmarks/score/manifest.json`; `tools/fetch_score.py --check`; CMake hash gate; registry search tests | Unmodified pinned files compiled/tested on host; native work is REQ-023. |
| REQ-023 | Pending q++ build logs, QNX registry campaign, witness, replay x/N, and repaired comparison | Native build/search/replay not verified. |
| REQ-024 | Pending separate-process QNX pipeline source and run evidence | Not implemented. |
| REQ-030 | `tests/test_cli.py::test_cli_discovers_writes_replays_and_checks_fingerprint`; `tests/test_replay.py`; `replay.json` → counts and `trials` | Host repeated replay/fingerprint/policy verified; complete source provenance and native fault witness pending. |
| REQ-031 | `tests/test_engine.py::test_reduction_keeps_real_grant_counts_and_reproduces`; `report.json` → `reduction` | Host constraint reduction verified; native/fault-action reduction pending. |
| REQ-032 | `tests/test_cli.py::test_cli_clean_inconclusive_and_comparison_exit_codes`; repaired case tests | Host campaign comparison verified; native comparison pending. |
| REQ-033 | `tests/test_cli.py`; generated `report.html` and `replay.html` | Host commands, exit codes, and report content tested; native integration pending. |
| REQ-034 | `tests/test_cli.py::test_cli_discovers_writes_replays_and_checks_fingerprint`; `tests/test_replay.py::test_replay_rate_counts_other_failures_clean_runs_and_timeouts`; raw replay observations | Host per-attempt evidence retained; native trace corroboration pending. |
| REQ-035 | Pending November 23 native throughput artifact with durations, quantiles, timeout count, and configuration | Not measured; no native throughput claimed. |
| REQ-036 | Pending final video reviewed against discovered native witness and repaired campaign | Not produced. |
| REQ-040 | `tools/check_publication.py` and staged hook; Git author/committer audit | Source checks and authorship audited; repeat at public release. |
| REQ-041 | Top-level `LICENSE`; upstream manifest/licenses/notices; `tools/fetch_score.py --check` | Original MIT and pinned upstream provenance present. |
| REQ-042 | README implementation table; host platform fields; this matrix | Host/native status explicit; update only with new evidence. |
| REQ-043 | GitHub metadata confirms creation on November 22, 2026 and detected MIT license; pending submission description, public repository/video URLs, video duration, and clean-checkout native reproduction | Creation/license verified; release acceptance pending; repository remains private. |

## Evidence motivating the cases

- [Confirmed S-CORE rollback ordering fix](https://github.com/eclipse-score/communication/pull/1553).
- [Historical gateway payload failure after restart](https://github.com/eclipse-score/inc_someip_gateway/issues/365).
- [Reported retained samples after subscription](https://github.com/eclipse-score/communication/issues/1429).
- [S-CORE notification readiness and intentional weak coupling](https://github.com/eclipse-score/communication/issues/1488#issuecomment-6922148420): declare the application's contract before treating an ordering observation as a middleware violation.
- [QNX receive IDs and migration](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.qnxsdp.migration/topic/kernel.html).
- [QNX MsgSend](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/m/msgsend.html).
- [QNX MsgReply](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/m/msgreply.html).

