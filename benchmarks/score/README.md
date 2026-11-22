# S-CORE registry benchmark

The manifest pins the registry before and after the known fix in
[communication PR 1553](https://github.com/eclipse-score/communication/pull/1553).
The bootstrap verifies the exact upstream headers, implementation, license, and
notice files. These remain unmodified in the ignored source cache.

The local service-ID and assertion adapters remove unrelated dependencies. The
transaction-log representation and executor control flow in the trial runner
are reduced models of the published algorithm. The full LoLa runtime is not
executed, and this is not a new upstream discovery.

Checkpoint calls are in the local caller, outside the unchanged registry source.
The search chooses between proxy callers; the scenario does not force the
failure order. Native QNX compilation and search are a separate acceptance
milestone from the initial host execution.

Upstream files are Apache-2.0 licensed. Their original `LICENSE` and `NOTICE`
are fetched and checked by the manifest. Local adapters and the harness use
the repository's MIT license.

