# Glossary

The words used in Interleave's reports and docs, in plain English.

| Term | Meaning |
| --- | --- |
| **Checkpoint** | A spot in your code where a worker stops and waits. Interleave decides which waiting worker goes next. On QNX the worker waits inside `MsgSend` until the coordinator replies. |
| **Order** (schedule) | One sequence of "who runs next" choices across all checkpoints in a run. |
| **Trial** | One run of the program under one order. |
| **Switch** | Moving to another worker while the current one could still keep going. This is how Interleave forces unusual orders. |
| **k** | The most switches a search is allowed per trial. `k=0` means no forced switches; `k=1` allows one. All seven QNX cases in the README first fail at `k=1`. |
| **Bounded search** | Trying every order allowed by the checkpoints and the `k` limit. |
| **Bounded clean** | Every order in the search passed. It means "no failure within these limits", not "no bugs anywhere". |
| **Violation** | A trial where the check failed, for example an old sample delivered as new. |
| **Witness** | The saved record of a failing order. You can replay it later. |
| **Reduce** (shrink) | Remove choices from the witness that are not needed, so only the steps that cause the failure remain. |
| **Replay** | Run the program again with the witness's order and see if it fails the same way. "20/20" means it failed the same way in all 20 tries. |
| **Compare** | Run the same search on the fixed version after the original fails. Passing it means the fix held within the same limits. |
| **Inconclusive** | The run could not give a clear answer, for example a timeout or a crash in the test setup. It never counts as a pass. |
| **Recovery contract** | A rule a restarted service must keep, such as "after a restart, only forward samples newer than the publisher's last one". |
| **Native** | Run on a real QNX 8.0 target (here, a QEMU virtual machine) instead of Linux processes. |

Exit codes for each command are listed in [LIMITS.md](../LIMITS.md).
