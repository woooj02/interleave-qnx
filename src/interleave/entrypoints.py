"""Route independent pthread tests through the same public CLI as examples."""
import json
from pathlib import Path


def dispatch_application(args, requested_build):
    command = args.command
    value = None
    if command in {"run", "replay", "audit", "compare"}:
        path = (args.campaign if command == "run" else args.witness if command == "replay"
                else args.acceptance if command == "audit" else args.before)
        if not path.is_file():
            return None
        try:
            value = json.loads(path.read_text())
        except json.JSONDecodeError:
            return None
        if not isinstance(value, dict):
            return None
    selected = (command == "run" and value and value.get("schema_version") == 2 or
                command == "replay" and value and isinstance(value.get("campaign"), dict) and value["campaign"].get("scenario") == "mutex" or
                command in {"audit", "compare"} and value and value.get("scenario") == "mutex" or
                command == "deploy" and args.program)
    if not selected:
        if command == "deploy" and args.license:
            raise ValueError("Use --program when staging independent application licenses")
        return None
    if args.backend or args.runners:
        raise ValueError("Independent pthread tests use a QNX target and their campaign's executable; omit --backend and --runners")
    from .sync_cli import main
    common = ["--build-dir", str(requested_build or Path("build-qnx-mutex"))]
    for name, flag in [(args.target, "--target"), (args.remote_dir, "--remote-dir")]:
        if name:
            common.extend([flag, name])
    if command == "run":
        return main(common + ["run", str(args.campaign), "--output", str(args.output)] + (["--progress"] if args.progress else []))
    if command == "replay":
        return main(common + ["replay", str(args.witness), "--runs", str(args.runs), "--output",
                              str(args.output or args.witness.parent / "replay")] + (["--progress"] if args.progress else []))
    if command == "deploy":
        tail = ["deploy"]
        for name in args.program:
            tail.extend(["--program", name])
        for name in args.license:
            tail.extend(["--license", name])
        if args.progress:
            tail.append("--progress")
        return main(common + tail)
    tail = ["audit", str(args.acceptance)] if command == "audit" else ["compare", str(args.before), str(args.after)]
    if args.output:
        tail.extend(["--output", str(args.output)])
    return main(common + tail)
