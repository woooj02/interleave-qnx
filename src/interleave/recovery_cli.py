"""Commands for reusable semantic recovery contracts and QNX observation export."""
import hashlib
import json
from pathlib import Path
from .artifacts import prepare_empty_directory
from .recovery import assess, need


def document(path):
    raw = path.read_bytes()
    need(len(raw) <= 16 * 1024 * 1024, "Recovery inputs must not exceed 16 MiB")
    def unique(pairs):
        value = {}
        for key, item in pairs:
            need(key not in value, "Duplicate JSON key in recovery input")
            value[key] = item
        return value
    def constant(_):
        raise ValueError("Nonfinite JSON number in recovery input")
    return json.loads(raw, object_pairs_hook=unique, parse_constant=constant), hashlib.sha256(raw).hexdigest()


def check(observations, contract, output, reference_path=None):
    data, data_hash = document(observations)
    policy, policy_hash = document(contract)
    reference, reference_hash = document(reference_path) if reference_path else (None, None)
    result = assess(data, policy, reference)
    result["input_files"] = dict(observation_sha256=data_hash, contract_sha256=policy_hash)
    if reference_hash:
        result["input_files"]["reference_sha256"] = reference_hash
    prepare_empty_directory(output)
    (output / "recovery.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(dict(status=result["status"], violations=len(result["violations"]),
                          uncertainties=len(result["uncertainties"]), assessed_flows=len(result["flows"]))))
    return {"clean": 0, "violation": 1, "inconclusive": 2}[result["status"]]


def native_window(trial, source):
    need(trial.get("scenario") == "gateway" and trial.get("status") == "complete" and
         trial.get("platform") == "qnx" and trial.get("control_transport") == "qnx-msgsend" and
         trial.get("target", {}).get("system") == "QNX" and
         str(trial.get("target", {}).get("release", "")).startswith("8.") and
         str(trial.get("consumer_execution", "")).startswith("separate observer process"),
         "This export requires a completed native QNX gateway trial with a separate consumer observer")
    data = trial["observations"]
    boundary = data["publisher_boundary"]
    session = boundary["gateway_session"]
    def sample(row):
        return dict(stream="samples", source_instance=row["source_instance"], sequence=row["sequence"], value=row["value"])
    selected = [r for r in data["consumer_samples"] if r["gateway_session"] == session]
    return dict(schema_version=1, kind="recovery-observation",
        publisher=dict(complete=True, publications=[sample(r) for r in data["publications"]], sessions=[
            dict(stream="samples", consumer="reader", session=session, source_instance=boundary["source_instance"],
                 watermark=boundary["sequence"])]),
        consumer=dict(complete=True, deliveries=[dict(**sample(r), consumer="reader", session=session) for r in selected]),
        provenance=dict(kind="retained-qnx-native-trial", **source, target=trial["target"],
                        runner_sha256=trial["runner_sha256"], restart_count=trial["restarts"],
                        projection=dict(gateway_session=session, omitted_prior_session_deliveries=len(data["consumer_samples"])-len(selected)),
                        scope="Final gateway session and its committed-sample ledger in a completed finite fixture. Stored native data; no new target execution."))


def export(report_path, selection, output):
    from .evidence import audit_report
    report, report_hash = document(report_path)
    need(isinstance(report, dict) and report.get("scenario") == "gateway" and report.get("platform") == "qnx", "Select a native gateway campaign")
    journal_path = report_path.parent / "trials.jsonl"
    journal = journal_path.read_bytes()
    need(len(journal) <= 64 * 1024 * 1024, "Native export journal exceeds 64 MiB")
    journal_hash = hashlib.sha256(journal).hexdigest()
    verified = audit_report(report_path)
    need(verified.get("passed") is True, "Native campaign audit did not pass")
    need(hashlib.sha256(report_path.read_bytes()).hexdigest() == report_hash, "Native report changed during export")
    need(hashlib.sha256(journal_path.read_bytes()).hexdigest() == journal_hash, "Native journal changed during export")
    if selection == "failure":
        trial = (report.get("failure") or {}).get("trial")
    elif selection == "reduced":
        trial = (report.get("reduction") or {}).get("trial")
    elif selection == "passing":
        trial = report.get("sample_passing_trial")
    else:
        need(selection.isdecimal() and int(selection) > 0, "Select failure, reduced, passing, or a positive search-trial number")
        trial = None
        for line in journal.splitlines():
            row = json.loads(line)
            if row.get("phase") == "search" and row.get("trial_number") == int(selection):
                trial = row["trial"]
                break
    need(isinstance(trial, dict), "The requested executed trial is absent from this campaign")
    observation = native_window(trial, dict(report_sha256=report_hash, selection=selection,
                                           journal_sha256=journal_hash))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as stream:
        stream.write(json.dumps(observation, indent=2) + "\n")
    print(json.dumps(dict(status="exported", source="retained native QNX observations", new_target_execution=False)))
    return 0
