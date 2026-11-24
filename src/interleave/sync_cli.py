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


def save(path, value):
    with path.open("x") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")


def page(path, value, data_name="report.json"):
    title = "Interleave / Synchronization"
    status = value["status"]
    body = html.escape(json.dumps(value, indent=2))
    count = value.get("total_trials", value.get("attempted_runs", 0))
    bound = value.get("bounds", {}).get("max_preemptions", "—")
    rate = value.get("reproduction_rate", "Not measured in this report")
    path.write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>body{{margin:0;background:#101311;color:#e7ece4;font:16px system-ui}}main{{max-width:1000px;margin:auto;padding:40px 24px}}h1{{font-size:clamp(28px,5vw,54px)}}small{{color:#b2c4b6}}.status{{border-left:4px solid #c2ef86;padding:16px;background:#1b251e}}pre{{padding:20px;background:#19201b;overflow:auto;font-size:13px;line-height:1.5}}summary{{cursor:pointer;padding:16px 0}}a{{color:#c2ef86}}</style>
<main><small>INTERLEAVE · QNX 8 · OPTIONAL MUTEX ADAPTER</small><h1>Synchronization campaign</h1><p class="status">{html.escape(status)}</p>
<p>Recorded executions: <strong>{count}</strong> · Declared preemption bound: <strong>{bound}</strong></p><p>Observed replay: <strong>{html.escape(str(rate))}</strong></p>
<p>Coverage applies to the declared pthread workers and intercepted mutex operations. Kernel wait confirmation and native rejected reentry are distinct results. This is not whole-OS determinism or a real-time deadline proof.</p>
<p><a href="{html.escape(data_name, quote=True)}">Machine-readable report</a> · <a href="trials.jsonl">Retained trial journal</a></p><details><summary>Inspect recorded evidence</summary><pre>{body}</pre></details></main></html>''')


@contextmanager
def journal(directory):
    prepare_empty_directory(directory)
    path = directory / "trials.jsonl"
    with path.open("x") as stream:
        count = [0]
        def record(value):
            stream.write(json.dumps(value, separators=(",", ":")) + "\n")
            stream.flush()
            count[0] += 1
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
    run = commands.add_parser("run")
    run.add_argument("campaign", type=Path)
    run.add_argument("--output", type=Path, required=True)
    replay = commands.add_parser("replay")
    replay.add_argument("witness", type=Path)
    replay.add_argument("--runs", type=int, default=20)
    replay.add_argument("--output", type=Path, required=True)
    verify = commands.add_parser("audit")
    verify.add_argument("report", type=Path)
    verify.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "audit":
            result = audit(args.report)
            if args.output:
                save(args.output, result)
            print(json.dumps(result))
            return 0
        if not args.target or not args.remote_dir:
            raise ValueError("This adapter requires a private QNX SSH target and versioned --remote-dir")
        if args.command == "deploy":
            print(json.dumps(deploy(args.build_dir, args.target, args.remote_dir, args.program, args.license)))
            return 0
        with journal(args.output) as (record, count), SyncBackend(args.build_dir, args.target, args.remote_dir) as backend:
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
