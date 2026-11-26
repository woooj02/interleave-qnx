"""An offline evidence walkthrough assembled from matching acceptance artifacts."""
import hashlib
import json
from pathlib import Path

from .contracts import violations
from .engine import checker_fingerprint
from .evidence import audit_acceptance
from .artifacts import reserve_empty_directory

ASSETS = Path(__file__).with_name("assets")


def web_safe(value):
    if isinstance(value, dict):
        return {key: web_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [web_safe(item) for item in value]
    return str(value) if type(value) is int and abs(value) > (1 << 53) - 1 else value


def _read(root, name):
    value = json.loads((root / name).read_text())
    if not isinstance(value, dict) or type(value.get("schema_version")) is not int or value["schema_version"] != 1:
        raise ValueError("Review requires versioned acceptance artifacts")
    return value


def _bounds(report):
    return {k: v for k, v in report["bounds"].items() if k != "variant"}


def load_review(root: Path) -> tuple[dict, list[str]]:
    audit = audit_acceptance(root)
    if not audit["passed"]:
        issue = audit["issues"][0]
        raise ValueError("Evidence audit failed: " + issue["file"] + ": " + issue["message"])
    acceptance = _read(root, "acceptance.json")
    platform = acceptance["platform"]
    if platform not in {"qnx", "posix-process"} or acceptance.get("passed") is not True:
        raise ValueError("Review requires a completed process acceptance bundle; retain incomplete reports separately")
    files = ["acceptance.json", "probes.json", "throughput/benchmark.json"]
    probes = _read_probes(root, platform)
    cases = {}
    for scenario in ("gateway", "registry"):
        faulty = _read(root, scenario + "-faulty/report.json")
        fixed = _read(root, scenario + "-fixed/report.json")
        replay = _read(root, scenario + "-faulty/replay.json")
        if (faulty["scenario"] != scenario or fixed["scenario"] != scenario or replay["scenario"] != scenario
                or faulty["variant"] != "faulty" or fixed["variant"] != "fixed" or replay["variant"] != "faulty"
                or any(r["platform"] != platform for r in (faulty, fixed, replay))
                or _bounds(faulty) != _bounds(fixed)
                or faulty["completion_policy"] != fixed["completion_policy"]
                or faulty["checker_sha256"] != fixed["checker_sha256"]
                or faulty["checker_sha256"] != checker_fingerprint()
                or faulty["fault_placement_domain"] != fixed["fault_placement_domain"]):
            raise ValueError("Review artifacts have mismatched scenario, platform, contract checker or bounds")
        if (not faulty.get("levels") or not fixed.get("levels")
                or faulty["status"] != "failure" or fixed["status"] != "clean_within_bounds"
                or faulty.get("search_necessity_gate") is not True
                or faulty["levels"][0]["preemption_bound"] != 0 or faulty["levels"][0]["status"] != "complete"
                or faulty["failure"]["bound"] not in {1, 2}
                or any(level["status"] != "complete" for level in fixed["levels"])):
            raise ValueError("Review requires established search gates and completed repaired comparisons")
        trial = faulty["reduction"]["trial"]
        if not violations(trial) or violations(fixed["sample_passing_trial"]):
            raise ValueError("Stored trial observations disagree with the claimed defect or repair")
        if scenario == "gateway" and not any(v["rule"] == "freshness" for v in violations(trial)):
            raise ValueError("Gateway review requires a recorded freshness violation")
        if platform == "qnx":
            for report in (faulty, fixed):
                target = report["target"]
                if target.get("system") != "QNX" or not target.get("release", "").startswith("8.") or report.get("control_transport") != "qnx-msgsend":
                    raise ValueError("QNX review lacks matching native target identity")
        if (replay["runner_sha256"] != trial["runner_sha256"] or replay["source_manifest"] != trial["source_manifest"]
                or replay["completion_policy"] != faulty["completion_policy"]):
            raise ValueError("Replay provenance differs from the discovered execution")
        reproduced = 0
        for attempt in replay["trials"]:
            t = attempt["trial"]
            if (t["platform"] != platform or t["runner_sha256"] != replay["runner_sha256"]
                    or t["source_manifest"] != replay["source_manifest"]):
                raise ValueError("Replay attempt provenance differs from its receipt")
            same = t["status"] == "complete" and replay["failure_rule"] in {v["rule"] for v in violations(t)}
            if same != attempt["reproduced"]:
                raise ValueError("Replay predicate disagrees with retained observations")
            reproduced += same
        if (len(replay["trials"]) != replay["attempted_runs"] or reproduced != replay["reproduced_runs"]
                or replay["reproduction_rate"] != f"{reproduced}/{replay['attempted_runs']}"):
            raise ValueError("Replay counts disagree with retained attempts")
        cases[scenario] = {"faulty": faulty, "fixed": fixed, "replay": replay,
                           "presented_violations": violations(trial)}
        files += [scenario + "-faulty/" + name for name in ("report.json", "replay.json", "witness.json", "trials.jsonl")]
        files += [scenario + "-fixed/" + name for name in ("report.json", "trials.jsonl")]
    # Stringify full-width identities before embedding in JavaScript, which uses
    # IEEE doubles. The downloadable original JSON remains byte-for-byte intact.
    data = {"schema_version": 1, "platform": platform, "acceptance": acceptance, "probes": probes, "cases": cases, "audit": audit}
    return web_safe(data), files


def _read_probes(root, platform):
    probes = json.loads((root / "probes.json").read_text())
    if (not isinstance(probes, dict) or not probes
            or any(p.get("passed") is not True or p.get("platform") != platform for p in probes.values())):
        raise ValueError("Review requires passing lifecycle probes")
    if platform == "qnx" and probes.get("interleave-control-probe", {}).get("receive_handle_bytes") != 8:
        raise ValueError("Review lacks verified QNX 8 receive-ID width")
    return probes


def write_review(root: Path, output: Path) -> dict:
    root, output = root.resolve(), output.resolve()
    if output == root or root.is_relative_to(output):
        raise ValueError("Choose a separate review output directory")
    data, files = load_review(root)
    # Read every input before writing output so incomplete bundles cannot leave
    # behind a misleading partially generated review.
    evidence = {}
    for name in files:
        source = root / name
        if source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(root):
            raise ValueError("Review is missing required raw evidence")
        evidence[name] = source.read_bytes()
        if hashlib.sha256(evidence[name]).hexdigest() != data["audit"]["artifacts_sha256"].get(name):
            raise ValueError("Evidence changed after audit; regenerate the review from a stable bundle")
    data["evidence_sha256"] = {name: hashlib.sha256(value).hexdigest() for name, value in evidence.items()}
    return write_snapshot(data, evidence, output)


def write_snapshot(data, evidence, output, controller="review.js"):
    """Shared offline shell for audited legacy and declared-contract results."""
    encoded = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    html = (ASSETS / "review.html").read_text().replace("/* REVIEW_CSS */", (ASSETS / "review.css").read_text())
    javascript = (ASSETS / "semantics.js").read_text() + "\n" + (ASSETS / controller).read_text()
    html = html.replace("/* REVIEW_JS */", javascript).replace("REVIEW_DATA", encoded)
    with reserve_empty_directory(output):
        for name, value in evidence.items():
            destination = output / "evidence" / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(value)
        (output / "audit.json").write_text(json.dumps(data["audit"], indent=2) + "\n")
        (output / "manifest.json").write_text(json.dumps({"schema_version": 1, "platform": data["platform"],
            "files": data["evidence_sha256"], "scope": "Matching recorded artifacts; no live target connection"}, indent=2) + "\n")
        temporary=output/".index.html.tmp"
        temporary.write_text(html)
        temporary.replace(output/"index.html")
    return {"status": "review_ready", "platform": data["platform"], "evidence_files": len(evidence),
            "entry": "index.html", "network_required": False}
