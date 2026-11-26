"""One declared-contract repair workflow, preserving completed and partial stages."""
from contextlib import redirect_stdout
import hashlib
import json
from pathlib import Path
import time

from .artifacts import reserve_empty_directory
from .contract_review import write_contract_review
from .engine import Campaign
from .recovery import digest, need
from .recovery_cli import document
from .recovery_search import compare, context, replay, run


def verify(before, candidate, backend, value, output, *, runs=20, progress):
    need(before.scenario == candidate.scenario == "gateway", "Verify currently uses the gateway process observation interface")
    need({k:v for k,v in before.__dict__.items() if k != "variant"} ==
         {k:v for k,v in candidate.__dict__.items() if k != "variant"}, "Verify requires identical campaign bounds and fault domain")
    need(type(runs) is int and 1 <= runs <= 10000, "Replay runs must be an integer between 1 and 10000")
    # Validate and snapshot the intended product promise once for all stages.
    value=context(value["contract"],value["reference"])
    with reserve_empty_directory(output):
        logs=output/"logs";logs.mkdir()
        state=dict(schema_version=1,kind="recovery-verification",status="in_progress",stages=[],
                   recovery_context_sha256=digest(value),requested_replays=runs,
                   controller_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                   scope="One fixed contract, final gateway session and matching declared process-search domain. No automatic SDK installation, guest startup or public deployment.")
        def save():
            temporary=output/".verification.json.tmp"
            temporary.write_text(json.dumps(state,indent=2)+"\n")
            temporary.replace(output/"verification.json")

        def perform(name,operation):
            row=dict(stage=name,status="running",log=f"logs/{name}.log")
            state["stages"].append(row);save()
            started=time.monotonic()
            try:
                with (output/row["log"]).open("x") as log, redirect_stdout(log):
                    code=operation()
                need(type(code) is int and code in {0,1,2}, "Unexpected verification stage result")
                row.update(status="complete",exit_code=code,elapsed_seconds=time.monotonic()-started)
                save()
                return code
            except BaseException as error:
                row.update(status="interrupted" if isinstance(error,KeyboardInterrupt) else "error",
                           elapsed_seconds=time.monotonic()-started)
                save()
                raise

        def finish(code,reason):
            state.update(status="repair_confirmed_within_bounds" if code==0 else
                         "candidate_violation" if code==1 else "inconclusive",exit_code=code,reason=reason)
            save()
            print(json.dumps({k:v for k,v in state.items() if k not in {"stages","controller_sha256"}}))
            return code

        save()
        try:
            discovery=perform("search",lambda:run(before,backend,value,output/"before",progress))
            report=json.loads((output/"before/report.json").read_text())
            state.update(platform=report["platform"],search_necessity_gate=report.get("search_necessity_gate"))
            save()
            if discovery!=1:
                return finish(2,"baseline_contains_no_violation" if discovery==0 else "baseline_incomplete")
            witness=json.loads((output/"before/witness.json").read_text())
            reproduced=perform("replay",lambda:replay(witness,backend,runs,output/"before",progress))
            replayed=json.loads((output/"before/replay.json").read_text())
            state["reproduction_rate"]=replayed["reproduction_rate"];save()
            if reproduced!=0:
                return finish(2,"baseline_not_reproduced_in_every_requested_attempt")
            perform("candidate",lambda:run(candidate,backend,value,output/"candidate",progress))
            result=perform("compare",lambda:compare(output/"before/report.json",output/"candidate/report.json",output/"comparison"))
            comparison=json.loads((output/"comparison/comparison.json").read_text())
            state["publisher_inputs_sha256"]=comparison["publisher_inputs_sha256"];save()
            def review():
                write_contract_review(output/"before/report.json",output/"candidate/report.json",output/"review")
                return 0
            perform("review",review)
            state["review_entry"]="review/index.html"
            return finish(result,"same_contract_scope_exhausted" if result==0 else
                          "candidate_still_violates_contract" if result==1 else "candidate_scope_incomplete")
        except KeyboardInterrupt:
            return finish(2,"interrupted; completed stages and partial execution records retained")
        except (OSError,ValueError,KeyError,TypeError,IndexError) as error:
            state["error"]=str(error)
            return finish(2,"stage_error; inspect the stage log and retained execution records")


def dispatch(args,requested_build,progress):
    import yaml
    from .process_backend import ProcessBackend
    need(args.backend != "threaded", "Verify requires a real process backend")
    need(not args.target or args.backend in {None,"qnx-ssh"}, "Target options require qnx-ssh")
    need(args.backend != "qnx-ssh" or args.target, "The QNX backend requires --target and --remote-dir")
    need(not args.remote_dir or args.target, "Remote directory requires a target")
    before=Campaign.from_dict(yaml.safe_load(args.before.read_text()))
    candidate=Campaign.from_dict(yaml.safe_load(args.after.read_text()))
    policy=document(args.recovery_contract)[0]
    reference=document(args.recovery_reference)[0] if args.recovery_reference else None
    with ProcessBackend(requested_build or Path("build"),target=args.target,remote_dir=args.remote_dir,runners=args.runners) as backend:
        return verify(before,candidate,backend,context(policy,reference),args.output,runs=args.runs,progress=progress)
