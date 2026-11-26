"""QNX synchronization campaigns: existing executables, no application profiles."""
import argparse
from contextlib import contextmanager
import hashlib
import html
import json
from pathlib import Path
import subprocess
import sys
from .artifacts import prepare_empty_directory
from .engine import explore, make_witness, replay_witness
from .sync import SyncBackend, SyncCampaign, deploy, oracle, reduce
from .sync_contract import fingerprint
from .sync_audit import audit
from .sync_compare import compare
from .progress import Progress


def save(path, value):
    with path.open("x") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")


def stopped_explanation(trial):
    reason = trial.get("reason", trial.get("oracle_error", ""))
    return {
        "no_observed_mutex_acquisition": "No verified application mutex acquisition was observed. Check the selected test and its worker count; this run cannot establish coverage.",
        "unsupported_api_or_main_activity_code_107": "The worker count differs from the threads created before the main thread's first join. Set the campaign's worker count to this test's actual count.",
        "unsupported_api_or_main_activity_code_110": "This test uses an application condition wait, which this mutex-only search does not model. Use the explicit-checkpoint interface for this test.",
        "unsupported_api_or_main_activity_code_122": "A worker called pthread_exit instead of returning normally. This worker lifecycle is outside the current execution policy.",
        "unsupported_api_or_main_activity_code_133": "A call came from a library outside the declared executable scope. Link the tested component into the executable for this version, or use the explicit-checkpoint interface.",
        "cpp_api_coverage_mismatch": "The C++ API count differs from the observed mutex requests. Retain the diagnostics; this adapter mismatch prevents a coverage result.",
    }.get(reason, "The run did not complete the declared search. Inspect the retained journal for the last attempt.")


def page(path, value, data_name="report.json"):
    escape = lambda v: html.escape(str(v))
    status = value["status"]
    title = {"failure": "A failing order was found", "clean_within_bounds": "The bounded search completed",
             "reproduced": "The witness reproduced", "not_reproduced": "Replay needs review",
             "inconclusive": "This run needs review"}.get(status, status.replace("_", " ").capitalize())
    count = value.get("total_trials", value.get("attempted_runs", 0))
    bound = value.get("bound", value.get("bounds", {}).get("max_preemptions", "—"))
    rate = value.get("reproduction_rate", "Not measured in this report")
    tone = "pass" if status in {"clean_within_bounds", "reproduced"} else "fail" if status == "failure" else "pending"
    failure = value.get("failure") or {}
    reduction = value.get("reduction") or {}
    trial = reduction.get("trial") or failure.get("trial") or value.get("inconclusive_trial") or value.get("sample_passing_trial") or {}
    if not trial and value.get("trials"):
        trial = value["trials"][0].get("trial", {})
    classification = trial.get("classification", "")
    explanation = "The recorded result is scoped to the declared workers and intercepted private mutex operations."
    if status == "inconclusive":
        explanation = stopped_explanation(trial)
    elif status in {"partial_reproduction", "not_reproduced"}:
        explanation = f"The saved failure predicate did not reproduce in every attempt. Observed replay: {rate}."
    elif trial.get("status") == "complete":
        if classification == "declared-test-exit":
            explanation = f"Your test returned declared failure code {trial['application_exit']}. Its own assertion failed under this order."
        elif classification == "native-rejected-nonrecursive-reentry":
            explanation = "A worker tried to lock a non-recursive mutex it already owned. QNX rejected the request with EDEADLK."
        elif classification == "kernel-mutex-wait-cycle":
            explanation = "Workers wait for mutexes held by one another. The QNX kernel confirmed their mutex waits."
        else:
            explanation = "The observed workers completed and the application exited successfully."
    cycle = trial.get("cycle", [])
    cycle_rows = "".join(f"<tr><td>Worker {escape(e['actor'])}</td><td>Mutex {escape(e['resource'])}</td><td>Worker {escape(e['owner'])}</td></tr>" for e in cycle)
    cycle_view = f"<section><h2>The lock dependency</h2><table><thead><tr><th>Waiting worker</th><th>Requested mutex</th><th>Current owner</th></tr></thead><tbody>{cycle_rows}</tbody></table></section>" if cycle_rows else ""
    decisions = trial.get("decisions", [])
    rows = "".join(f"<tr><td>{i}</td><td>Worker {escape(d['actor'])}</td><td>{escape(d['operation'])}</td><td>Mutex {escape(d['resource'])}</td><td>{escape(d['preemptions'])}</td></tr>" for i,d in enumerate(decisions[:128]))
    trace_view = f"<details><summary>Recorded worker order · {len(decisions)} mutex grants</summary><div class=scroll><table><thead><tr><th>Step</th><th>Worker</th><th>Operation</th><th>Mutex</th><th>Switches so far</th></tr></thead><tbody>{rows}</tbody></table></div><p>Showing {min(128,len(decisions))} grants. The full trial journal is linked below.</p></details>" if rows else ""
    reduced = ""
    if reduction:
        before, after = reduction["before"], reduction["after"]
        reduced = f"<section><h2>A smaller regression test</h2><p>Forced ordering choices: <strong>{before['constraints']} → {after['constraints']}</strong>. Executed grants: <strong>{before['executed_grants']} → {after['executed_grants']}</strong>.</p><p>Accepted removals were executed again and checked against the same failure predicate.</p></section>"
    output = "".join(f"<h3>{label}</h3><pre>{escape(trial[field])}</pre>" for field,label in [("application_stdout","Test output"),("application_stderr","Test diagnostics")] if trial.get(field))
    output = f"<section>{output}</section>" if output else ""
    necessity = value.get("search_necessity_gate")
    normal = "The complete zero-switch search passed before this failure was found." if necessity is True else ""
    switch_text = f"k={bound} permits at most {bound} forced {'switch' if bound==1 else 'switches'} away from a worker that can continue." if isinstance(bound,int) else "The witness retains the recorded switch bound."
    path.write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Interleave · Synchronization</title>
<style>body{{margin:0;background:#101311;color:#e7ece4;font:16px system-ui;line-height:1.6}}main{{max-width:1000px;margin:auto;padding:40px 24px}}h1{{font-size:clamp(28px,5vw,54px);line-height:1.1}}small,p{{color:#b2c4b6}}strong{{color:#e7ece4}}.status{{border-left:4px solid #c2ef86;padding:16px;background:#1b251e}}section,details{{margin:28px 0}}pre{{padding:20px;background:#19201b;overflow:auto;font-size:13px;line-height:1.5}}summary{{cursor:pointer;padding:16px 0}}a{{color:#c2ef86}}table{{border-collapse:collapse;width:100%;text-align:left;white-space:nowrap}}td,th{{padding:10px;border-bottom:1px solid #344138}}.scroll{{overflow:auto}}.metrics{{display:flex;flex-wrap:wrap;gap:28px}}.metrics strong{{display:block;font-size:28px}}</style>
<style>.status.fail{{border-color:#ef968f;background:#321e1c}}.status.pending{{border-color:#efc877;background:#30291a}}</style>
<main><small>INTERLEAVE · QNX 8 · SYNCHRONIZATION TEST</small><h1>{escape(title)}</h1><p>{escape(trial.get('application_name', 'Application test'))} · {escape(trial.get('workers', value.get('bounds', {}).get('workers', '—')))} workers</p><p class="status {tone}">{escape(explanation)}</p><p>{escape(normal)}</p>
<div class="metrics"><div><small>Search or replay attempts</small><strong>{count}</strong></div><div><small>Switch bound</small><strong>{escape(bound)}</strong></div><div><small>Observed replay</small><strong>{escape(rate)}</strong></div></div><p>{escape(switch_text)}</p>
{cycle_view}{reduced}{output}{trace_view}
<p><a href="{html.escape(data_name, quote=True)}">Machine-readable report</a> · <a href="trials.jsonl">Full trial journal</a></p><details><summary>Technical details and execution scope</summary><p>Coverage is limited to declared workers and intercepted private mutex operations. A successful bounded result applies to that scope. Test exit-code replay checks the same declared code; it does not infer the assertion's cause.</p><pre>{escape(json.dumps(value, indent=2))}</pre></details></main></html>''')


@contextmanager
def journal(directory, progress):
    prepare_empty_directory(directory)
    path = directory / "trials.jsonl"
    with path.open("x") as stream:
        count = [0]
        def record(value):
            stream.write(json.dumps(value, separators=(",", ":")) + "\n")
            stream.flush()
            count[0] += 1
            progress(value)
        yield record, count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", type=Path, default=Path("build-qnx-mutex"))
    parser.add_argument("--target")
    parser.add_argument("--remote-dir")
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("deploy")
    stage.add_argument("--program", action="append", required=True)
    stage.add_argument("--license", action="append", default=[])
    stage.add_argument("--progress", action="store_true")
    run = commands.add_parser("run")
    run.add_argument("campaign", type=Path)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--progress", action="store_true")
    replay = commands.add_parser("replay")
    replay.add_argument("witness", type=Path)
    replay.add_argument("--runs", type=int, default=20)
    replay.add_argument("--output", type=Path, required=True)
    replay.add_argument("--progress", action="store_true")
    verify = commands.add_parser("audit")
    verify.add_argument("report", type=Path)
    verify.add_argument("--output", type=Path)
    comparison = commands.add_parser("compare")
    comparison.add_argument("before", type=Path)
    comparison.add_argument("after", type=Path)
    comparison.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    progress = Progress(getattr(args, "progress", False) or sys.stderr.isatty())
    try:
        if args.command == "compare":
            result, code = compare(args.before, args.after, args.output)
            print(json.dumps(result))
            return code
        if args.command == "audit":
            result = audit(args.report)
            if args.output:
                save(args.output, result)
            print(json.dumps(result))
            return 0
        if not args.target or not args.remote_dir:
            raise ValueError("This adapter requires a private QNX SSH target and versioned --remote-dir")
        if args.command == "deploy":
            progress.note("Transferring application binaries and verifying QNX identities")
            print(json.dumps(deploy(args.build_dir, args.target, args.remote_dir, args.program, args.license)))
            return 0
        progress.note("Preparing the QNX application runner and checking binary identities")
        with journal(args.output, progress) as (record, count), SyncBackend(args.build_dir, args.target, args.remote_dir) as backend:
            if args.command == "run":
                campaign = SyncCampaign.from_dict(json.loads(args.campaign.read_text()))
                result = explore(campaign, backend, record, oracle=oracle, checker_sha256=fingerprint())
                if result["status"] == "failure":
                    result["reduction"] = reduce(campaign, backend, result["failure"], record)
                    save(args.output / "witness.json", make_witness(result, checker_sha256=fingerprint()))
                result["trial_journal"] = dict(file="trials.jsonl", records=count[0], sha256=hashlib.sha256((args.output / "trials.jsonl").read_bytes()).hexdigest())
                save(args.output / "report.json", result)
                page(args.output / "report.html", result)
                verified = audit(args.output / "report.json")
                save(args.output / "audit.json", verified)
                print(json.dumps(dict(status=result["status"], search_trials=result["total_trials"], audit=verified["verified"])))
                return {"clean_within_bounds": 0, "failure": 1, "inconclusive": 2}[result["status"]]
            witness = json.loads(args.witness.read_text())
            result = replay_witness(witness, backend, args.runs, record, oracle=oracle,
                                    campaign_type=SyncCampaign, checker_sha256=fingerprint())
            save(args.output / "replay.json", result)
            page(args.output / "replay.html", result, "replay.json")
            print(json.dumps(dict(status=result["status"], observed_reproduction_rate=result["reproduction_rate"], inconclusive_runs=result["inconclusive_runs"])))
            return 0 if result["reproduced"] else 2
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print("Synchronization campaign not verified: " + str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
