# Interleave

Find recovery-order failures, reduce their ordering constraints, and replay the
same contract violation. Interleave targets QNX 8 and provides a Linux process
backend for local verification.

The offline evidence review takes you from historical data accepted as fresh to
the searched order, reduced witness, repeated native replay, and repaired result.
Use the [QNX target setup](#qnx-8-target-setup) for the complete native workflow.

The first cases are a gateway that advertises readiness before initializing its
forwarding cursor, and a reduced benchmark compiling the unmodified S-CORE
rollback registry before and after its known fix. The
[frozen requirements and verification matrix](docs/requirements.md) define scope
and distinguish implemented source from verified target behavior.

The optional [QNX connection recovery profile](docs/coid-recovery.md) adds a
documented stale death-notification / reused connection-ID case. It uses the
same search, reduction, replay and campaign audit interfaces, with an independent
kernel connection-table and endpoint probe. It preserves the two required cases.

## Who this helps

An integration engineer testing an embedded service's recovery needs to know
whether the replacement handles surviving state correctly. A restarted gateway
can look healthy while forwarding an old sample as fresh. Interleave makes the
contract, restart placement and caller order explicit, retains a counterexample,
and checks the proposed repair under the same bounded campaign.

QNX makes this a relevant native test: its services run in isolated processes,
and a failed service can often be restarted while the OS continues. The
[QNX architecture guide](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.user_guide/topic/os_intro_Unique.html)
describes that recovery model. Interleave exercises the QNX application and
messaging path directly; its checkpoints control a declared execution projection.
It does not establish production deadline guarantees, application safety
certification or exhaustive kernel scheduling coverage.

Systematic concurrency testing and replay have established prior art, including
[CHESS](https://www.microsoft.com/en-us/research/publication/chess-a-systematic-testing-tool-for-concurrent-software/).
Interleave's contribution is the QNX recovery workflow: searched process restart,
publisher-owned session contracts, checked witnesses and reusable native control.
The algorithm is not claimed as new. In the
[matched controlled-scheduler measurements](docs/scheduler-comparison.md#recorded-v1-experiment),
random sampling found these existing bugs sooner. The measured strength of the
bounded method is completing its declared repair-verification scope with checked
evidence.

## What works now

The default backend runs compiled applications in **real processes**. The search
chooses a gateway restart placement and checkpoint order; the runner terminates
the old gateway with SIGKILL and starts a replacement that reopens retained
shared memory. The publisher and consumer continue running. A publisher-side
ledger catches historical data accepted as fresh even when process-alive checks
remain green.

| Component | Evidence |
| --- | --- |
| Separate-process gateway, retained ring, kill/replacement, and session handshake | Built and exercised on Linux and QNX 8.0.0 |
| Search over restart placements and iterative preemption bounds | Both native faulty cases pass complete k=0 searches and first fail at k=1 |
| Pinned upstream registry and repaired comparison | Unmodified registry files compiled with q++; native repairs clean through k=2 |
| Witness reduction, repeated replay, source/checker fingerprints | Both native failures replay 20/20; reduced constraints are rechecked |
| Optional QNX connection recovery | Documented stale death-notification case first fails at k=1, trial 4; replay 20/20; repair clean in 14 trials through k=2 ([receipt](docs/coid-validation.json)) |
| Offline timelines, comparison reports, per-trial journals, throughput measurement | Generated from actual observations |
| Native QNX MsgSend/MsgReceive/MsgReply transport, rcvid_t, control probes, cross-build targets | All six current executables built and executed on QNX; lifecycle probes pass with 8-byte receive IDs |
| Persistent SSH transport and versioned target deployment | Native acceptance passed over SSH with matching runner hashes |
| Instrumented kernel capture | 20 native replays corroborated by process lifetimes, restart signal/order, and IPC grant order; decoder limitations below |
| Offline evidence review | Six connected stages, scrubbed actor timeline, raw evidence downloads and hashes; rejects mismatched provenance and replay counts |
| Installable C++ harness and standalone client | Relocated SDK builds a separate registry client on Linux and QNX; native search finds the known race, replay is 20/20, repair is clean through k=2 |

**Linux results do not establish QNX execution.** The `qnx-ssh` backend rejects
a Linux runner. Every report and witness records the execution platform.

## Local quick start

Requires Linux, Python 3.10+, CMake, a C++17 compiler, and network access for the
small pinned dependency bootstrap. No embedded hardware is required.

```sh
python3 -m venv .venv
. .venv/bin/activate
env -u PYTHONPATH python -m pip install -e . pytest
python tools/fetch_dependencies.py
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel 1
env -u PYTHONPATH PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q
```

Run the complete local workflow, including lifecycle probes, timing samples,
both faulty/fixed campaigns, 20 replays per witness, and comparison reports:

```sh
python tools/validate.py --local --output runs/local-acceptance
interleave review runs/local-acceptance --output runs/local-review
```

Open `runs/local-review/index.html` for the connected walkthrough. It works
offline and labels these results as host evidence. The review copies matching
raw artifacts without changing their bytes and records their hashes. It is a
viewer of retained executions; its trace controls do not run a live target.
Select a grant in the timeline to inspect its actor, incarnation, occurrence,
preemption cost and exact receive handle. The slider, arrow keys and previous /
next controls follow the same recorded grants. The **Evidence & scope** panel
links to the audit and states the limits of the saved execution. Freshness
labels use each sample's own publisher session and exact 64-bit comparisons.

Audit an acceptance bundle without running its target:

```sh
interleave audit runs/local-acceptance --output runs/local-audit.json
# Or audit one campaign without the full acceptance bundle:
interleave audit runs/gateway-faulty/report.json --output runs/discovery-audit.json
```

The audit reconstructs the explored checkpoint-prefix frontier from every search
journal, rechecks actor choices and preemption costs, verifies reductions against
their reruns, and recounts all replay outcomes. It also recomputes timing
quantiles from retained samples. Exit 0 means complete, internally consistent
acceptance evidence; exit 2 includes file-specific diagnostics. The review runs
this audit before exporting and includes the receipt and original evidence.
This validates the supplied records, not the trustworthiness of their origin
or coverage of undeclared operating-system events.

CLI replay also flushes a new `replay-attempts-*.jsonl` diagnostic journal as each
attempt starts and completes. On interruption it retains completed observations
and any started attempt whose target outcome remains unknown. Ctrl-C exits 2;
an unfinished journal does not establish a reproduction rate or a clean result.
Start markers record the host call; completed records supply target observations.
The completed `replay.json` remains the artifact used by the evidence audit.

Campaign and benchmark output directories must be new or empty. The full
acceptance validator requires a new directory. Reusing one exits 2 without
replacing its retained evidence. A completed replay also requires a fresh
`--output` for another execution; its default is still the witness directory
for the first replay. Concurrent replays cannot share an output. Interrupted
attempt journals remain intact and are never folded into a later replay's rate.
If an interrupted process leaves an output reservation, select a fresh directory.

For one campaign, exit 0 means its completed evidence is consistent, including
a correctly documented failure. `run` and `compare` retain the application
outcome exit codes above. A single discovery can be audited before replay or
before a repaired counterpart exists. Before confirming a repair, `compare`
audits the completed campaign journals and checks matching target identity and
control transport. An unsupported clean claim exits 2.

Evidence is pinned to its contract checker. After changing the oracle,
regenerate acceptance and witnesses, or use the historical code revision;
editing a fingerprint does not make old evidence compatible. The
[oracle/consistency validation receipt](docs/consistency-validation.json) records
the newer native run separately from the preserved initial native receipt.

Or run each part directly:

```sh
interleave run campaigns/gateway_faulty.yaml --output runs/gateway-faulty
interleave replay runs/gateway-faulty/witness.json --runs 20
interleave run campaigns/gateway_fixed.yaml --output runs/gateway-fixed
interleave compare runs/gateway-faulty/report.json runs/gateway-fixed/report.json --output runs/gateway-comparison
interleave run campaigns/registry_faulty.yaml --output runs/registry-faulty
interleave run campaigns/registry_fixed.yaml --output runs/registry-fixed
interleave benchmark --scenario registry --runs 20 --warmup 3 --output runs/throughput
```

`run` exits **0** for completed bounded clean, **1** for a violation, and **2**
for inconclusive execution or invalid input. A faulty campaign is expected to
exit 1. `replay` exits 0 only when all requested fresh attempts reproduce the
same predicate; a partial or absent reproduction exits 2. `compare` exits 0 for
a compatible failing baseline followed by bounded clean, 1 if the candidate
still fails, and 2 for an inconclusive/incompatible comparison. Without a recorded
baseline violation, `compare` always exits 2.

Open `report.html`, `replay.html`, or `comparison.html` in the corresponding
output directory. `trials.jsonl` retains every search and reduction attempt,
including rejected candidates. Passing reports include one observed passing
execution; coverage is listed separately. Missing transport traces are marked
unavailable rather than assigned invented grant or restart counts.

## Checkpoint and fault scope

The controller enumerates actor choices while preserving program order and
application dependencies. It counts a preemption only when switching away from
an actor that can continue. MsgSend/checkpoint waiting is not application
blocking. Unconstrained grants use `continue_enabled_else_lowest_v1`: continue
the previous enabled actor, otherwise choose the lowest enabled actor ID.

The gateway's default restart choices are before grant 0 or grant 2; the complete
placement domain is explored at every bound. Choosing a placement costs no
preemption. Actor switches around it follow the normal counting rule. Override
the declared domain explicitly when needed:

```yaml
schema_version: 1
scenario: gateway
variant: faulty
contract: fresh-only
faults:
  restart_placements: [0, 1, 2]
bounds:
  max_preemptions: 2
  max_restarts: 1
  max_grants: 32
  max_trials: 500
  max_seconds: 300
  trial_timeout: 10
```

The consumer is a separate observer process. Its synchronous data acknowledgement
completes one forwarder segment; its internal instructions are not independently
enumerated. Checkpoint search covers the declared projection, not every kernel
schedule. A native trace can corroborate an execution without expanding that
coverage claim.

Publication and boundary capture use the publisher's synchronization domain.
A sample committed after capture, including during the handshake, is fresh for
that session. The ledger receives publisher observations directly through the
control transport, independently of the gateway. The repaired gateway must
deliver post-boundary data; dropping everything cannot pass.

To integrate another component into one of these existing contract profiles,
install the [native harness SDK](docs/native-harness.md) and provide a worker
adapter in a separate CMake project. The
[standalone registry client](examples/registry-client) uses that interface
without compiling coordinator source or changing the host engine. This example
is authored here and does not establish external user adoption.
Use `--runners FAULTY FIXED` to retain a separate application's executable names;
the [selection receipt](docs/runner-validation.json) distinguishes a fresh host
consumer build from new QNX executions of unchanged, retained SDK binaries.

The older threaded fixture is available with `--backend threaded`. It begins
after a modeled restart and does not satisfy process-restart requirements.

## Compare controlled scheduling policies

Measure normal completion, seeded random eligible-actor choices, and the bounded
search on the same application and contract:

```sh
interleave compare-schedulers campaigns/gateway_faulty.yaml \
  --repeats 24 --trials 64 --seed 0 --output runs/gateway-schedulers
interleave audit-schedulers runs/gateway-schedulers/report.json
```

The offline `report.html` keeps no-discovery runs in their denominator and
distinguishes sampled executions without a violation from an exhausted bounded
search. Target-side sampling receives one seed in the whole-trial manifest;
there is no host network round trip per choice. The default `run` search and
completion policy are unchanged. See the
[experiment protocol and limits](docs/scheduler-comparison.md).

## QNX 8 target setup

Get a free non-commercial SDK license through [QNX Everywhere](https://www.qnx.com/getqnx),
accept/deploy it, and install QNX SDP 8.0 using QNX Software Center. Install
`com.qnx.qnx800.quickstart.qemu` for the official QEMU image. The
[QNX QEMU guide](https://www.qnx.com/developers/docs/qnxeverywhere/com.qnx.doc.target_images/topic/qsti_qemu/getting_started.html)
documents unpacking the image and launching it with `mkqnximage --run`.
QEMU 8 is suitable for this terminal workflow; Vulkan is unnecessary.

On Ubuntu 24.04, install QEMU into the project cache without changing system
packages, or use an existing system installation:

```sh
python tools/install_qemu.py
. tools/activate_tools.sh
qemu-system-x86_64 --version
interleave doctor
```

Cross-build with the SDK's **q++ `gcc_ntox86_64` variant**, C++17, for **QNX 8
x86_64 under QEMU**:

```sh
python tools/build_qnx.py
# For an SDK installed elsewhere:
python tools/build_qnx.py --sdk-root /path/to/your/sdk
```

The script detects a sourced SDK, the standard `qnx800` location, or the explicit
override. It builds both process runners, the C checkpoint probe, and the control
lifecycle probe. The exact SDK package version, compiler, OS release, and target
configuration are recorded with native evidence. The verified guest uses QEMU
8.2.2, KVM, 2 vCPUs, 2 GiB RAM, QNX 8.0.0, and `procnto-smp-instr`; q++ uses
GCC 12.2.0. The baseline is `com.qnx.qnx800/8.0.0.00141T202311271501L`, with
`com.qnx.qnx800.quickstart.qemu/0.5.0.00050T202609021847L` installed.

If Software Center is installed but requires its own myQNX sign-in, run this in
your local terminal before cross-building:

```sh
python3 tools/install_sdk.py
```

It prompts for your password with input hidden, activates your assigned license,
and installs SDP 8 plus the official QEMU image into `.cache/qnx800`. This path is
detected by `build_qnx.py`. The helper uses QNX's documented
[options-file authentication](https://www.qnx.com/developers/docs/qsc/com.qnx.doc.qsc.user_guide/topic/commandline_qsc.html)
to keep credentials out of process arguments and QSC's command-line logging.
The temporary credentials file has owner-only permissions and is removed on
completion, failure, or a normal interruption. Diagnostics and setup status stay
in ignored `.cache/qnx-software-center/`; never commit vendor configuration,
credentials, license files, or SDK contents. A browser sign-in alone does not
authenticate Software Center. SDK installation does not establish native
execution.

For a compact terminal guest, the helper builds an image from your licensed SDK
with `mkqnximage`. It derives the library names needed by the generic templates
from the installed ELF SONAMEs, including the C and C++ runtimes. It creates a
private test identity, pins the generated host key, and exposes SSH only on
loopback with guest egress restricted. KVM is used when accessible; otherwise
the helper uses TCG. No embedded hardware or global SSH configuration is needed:

```sh
python tools/qnx_vm.py start
export INTERLEAVE_SSH_CONFIG="$PWD/.cache/qnx-native/ssh/config"
ssh -F "$INTERLEAVE_SSH_CONFIG" interleave-native uname -srm
```

Allow the guest to finish booting before deploying. `status` and `stop` manage
this guest through its private QMP socket. The image, keys, logs, and SDK stay
in ignored `.cache/`. Each boot uses a disposable disk overlay: changes made during that boot are
discarded when the guest stops. Deploy again after every boot and copy evidence
to the host before stopping. The base image stays unchanged. See the
[disk isolation validation](docs/qnx-guest-isolation.json) for the two-boot check.
Alternatively, use an existing QNX guest and your own SSH
host alias; omit `INTERLEAVE_SSH_CONFIG` to use your normal OpenSSH settings.

Deploy the cross-built binaries into a versioned release directory:

```sh
interleave --build-dir build-qnx --target interleave-native --remote-dir /tmp/interleave deploy
```

Deployment verifies both runner hashes and their QNX 8 identity. Use the returned
release directory in the native acceptance command:

```sh
python tools/validate.py --target interleave-native --remote-dir /tmp/interleave/release-REPLACE_WITH_RETURNED_ID --output runs/native-acceptance
interleave review runs/native-acceptance --output runs/native-review
```

This runs the native lifecycle probes, measures end-to-end trial cost, searches
both registry revisions and the gateway, rechecks reduction candidates, repeats
witnesses, and writes comparisons. The host sends one complete manifest per
trial over a persistent SSH session. Every checkpoint decision happens locally
on the target. Python and an SFTP server are not required on QNX.

The native gateway fails on trial 8 and the registry on trial 5, both at k=1.
The repaired campaigns complete 45 and 22 trials respectively across bounds
0–2. Gateway reduction changes 13 constraints to 1 while retaining 13 executed
grants and one restart; registry reduction changes 6 constraints to 2 while
retaining 6 grants. The 20-run registry timing sample after 3 warm-ups measured
p50 5.00 ms, p95 5.82 ms, and no inconclusive runs. These are observations on
this VM and declared checkpoint projection, not universal timing guarantees.

To retain native trace corroboration after a QNX witness exists:

```sh
python tools/capture_trace.py runs/native-acceptance/gateway-faulty/witness.json --target interleave-native --remote-dir /tmp/interleave/release-REPLACE_WITH_RETURNED_ID --output runs/native-trace
# Source your SDK environment so traceprinter is available, then:
traceprinter -f runs/native-trace/kernel.kev -o runs/native-trace/kernel.txt
python tools/correlate_trace.py runs/native-trace/replay.json --decoded runs/native-trace/kernel.txt --kernel-trace runs/native-trace/kernel.kev --output runs/native-trace/correlation.json
```

This uses QNX [tracelogger](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/t/tracelogger.html)
in wide mode with a bounded duration and file size. It requires root access and
an instrumented kernel. The capture is marked uncorrelated until its events are
checked against trial/process/receive-ID evidence. Tracing can affect timing;
neither a captured session nor a successful replay establishes exhaustive
coverage. A 20-second native capture retained about 19.8 MB and corroborated all
20 replays using process lifetimes, SIGKILL/replacement order, and successful
IPC receive/reply order. The installed decoder displays only the low 32 bits of
receive IDs: correlation also requires coordinator/sender PID, actor, and
process lifetime; upper receive-ID bits remain uncorroborated. Full-width IDs
remain in native observations. Trial IDs are linked through those process
records, not decoded from kernel payloads. `capture_trace.py` leaves its receipt
uncorrelated; the separate `correlation.json` records the checks and limits.

## QNX implementation to inspect

- `native/process/protocol.hpp`: `Client::exchange` uses timed `MsgSend`;
  `Server::receive` uses `MsgReceive`; `Server::reply` uses `MsgReply`. Receive
  handles retain full-width `rcvid_t`. Control channels omit `_NTO_CHF_UNBLOCK`.
- `native/process/runner.cpp`: actor/trial/incarnation/occurrence validation,
  scheduling, actual process restart, and source-authorized observations. It is
  built once as the installable coordinator library.
- `native/process/default_application.cpp`: publisher, gateway, consumer and
  registry adapters, including the deliberate gateway defect and repair.
- `native/process/harness.hpp`: application/worker source interface;
  `cmake/InterleaveApplication.cmake` builds separately maintained clients with
  client and harness source fingerprints.
- `native/process/state.hpp`: `shm_open`/`mmap` ring reattachment, process-shared
  synchronization, ownership, and abort cleanup.
- `native/process/control_probe.cpp`: actual timeout, late-reply rejection,
  stale-grant rejection, channel abort, and coordinator-process death probes.
- `cmake/qnx-x86_64.cmake`: QNX SDK compiler selection and x86_64 target variant.

The gateway defect is deliberately introduced and report-inspired. It is not
claimed as a newly found upstream QNX bug. The registry comparison reproduces a
known S-CORE fix using its original files and a reduced executor/log harness;
see [benchmark provenance](benchmarks/score/README.md).

## Publication

Original code is MIT licensed, copyright Aryan Neopane. Fetched S-CORE files keep
their Apache-2.0 licenses/notices, and nlohmann/json keeps its MIT license. Exact
revisions and SHA256 values are recorded in `benchmarks/score/manifest.json` and
`third_party/json.json`; bootstrap executes no upstream scripts.

The repository remains private during development. SDK files, environments,
downloaded packages, builds, credentials, and raw run artifacts are ignored.
Submission drafts, tutorials prepared for submission, recordings, and captions
remain local. The publication check rejects them even if force-added to Git.
Check staged content before committing:

```sh
git config core.hooksPath .githooks
python tools/check_publication.py
```
