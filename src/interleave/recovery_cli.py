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


def process_window(trial, source):
    need(trial.get("scenario") == "gateway" and trial.get("status") == "complete" and
         str(trial.get("consumer_execution", "")).startswith("separate observer process"),
         "A completed gateway process trial with a separate consumer observer is required")
    native = (trial.get("platform") == "qnx" and trial.get("control_transport") == "qnx-msgsend" and
              trial.get("target", {}).get("system") == "QNX" and str(trial["target"].get("release", "")).startswith("8."))
    host = trial.get("platform") == "posix-process" and trial.get("control_transport") == "unix-seqpacket"
    need(native or host, "Unsupported recovery observation transport/platform")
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
        provenance=dict(kind="process-trial-observation", **source, platform=trial["platform"], target=trial["target"],
                        runner_sha256=trial["runner_sha256"], restart_count=trial["restarts"],
                        projection=dict(gateway_session=session, omitted_prior_session_deliveries=len(data["consumer_samples"])-len(selected)),
                        scope="Final gateway session and its committed-sample ledger in a completed finite fixture. Conversion itself performs no target execution."))


def native_window(trial, source):
    need(trial.get("platform") == "qnx", "This export requires actual QNX process observations")
    return process_window(trial, source)


def native_campaign(report_path):
    """Read and audit one immutable snapshot of a retained native campaign."""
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
    return report, [json.loads(line) for line in journal.splitlines()], dict(
        report_sha256=report_hash, journal_sha256=journal_hash), verified


def export(report_path, selection, output):
    report, journal, source, _ = native_campaign(report_path)
    if selection == "failure":
        trial = (report.get("failure") or {}).get("trial")
    elif selection == "reduced":
        trial = (report.get("reduction") or {}).get("trial")
    elif selection == "passing":
        trial = report.get("sample_passing_trial")
    else:
        need(selection.isdecimal() and int(selection) > 0, "Select failure, reduced, passing, or a positive search-trial number")
        trial = None
        for row in journal:
            if row.get("phase") == "search" and row.get("trial_number") == int(selection):
                trial = row["trial"]
                break
    need(isinstance(trial, dict), "The requested executed trial is absent from this campaign")
    observation = native_window(trial, dict(**source, selection=selection))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as stream:
        stream.write(json.dumps(observation, indent=2) + "\n")
    print(json.dumps(dict(status="exported", source="retained native QNX observations", new_target_execution=False)))
    return 0


def assess_campaign(windows, policy, *, frontier_complete, reference=None):
    """Recheck observed windows; changing a contract never completes a stopped search."""
    results = [dict(**identity, assessment=assess(window, policy, reference)) for identity, window in windows]
    need(bool(results), "No executed search windows to assess")
    uncertainties = [] if frontier_complete else [dict(rule="unexplored_native_frontier",
        detail="The original search stopped before exhausting its declared domain. A new policy cannot turn observed passes into a complete search.")]
    statuses = [r["assessment"]["status"] for r in results]
    status = ("violation" if "violation" in statuses else "inconclusive" if uncertainties or "inconclusive" in statuses else "clean")
    return dict(schema_version=1, kind="recovery-campaign-assessment", status=status, trials=results,
                assessed_trials=len(results), native_frontier_complete=frontier_complete, uncertainties=uncertainties,
                counts={s: statuses.count(s) for s in ("clean", "violation", "inconclusive")},
                scope="Contract re-evaluation of already executed native search windows. No new target execution, schedules, or replay attempts. Original replay counts do not establish reproduction of a newly selected predicate.")


def campaign(report_path, contract_path, output, reference_path=None):
    policy, policy_hash = document(contract_path)
    reference, reference_hash = document(reference_path) if reference_path else (None, None)
    report, journal, source, audited = native_campaign(report_path)
    windows = []
    for row in journal:
        if row.get("phase") == "search":
            identity = {k: row[k] for k in ("trial_number", "bound", "restart_at")}
            windows.append((identity, native_window(row["trial"], dict(**source, selection=str(row["trial_number"])))))
    result = assess_campaign(windows, policy, frontier_complete=report["status"] == "clean_within_bounds", reference=reference)
    result.update(input_files=dict(**source, contract_sha256=policy_hash),
                  original_search=dict(status=report["status"], bounds=report["bounds"],
                                       complete_bounds=audited["cases"][0]["complete_bounds"],
                                       fault_placement_domain=report["fault_placement_domain"]))
    if reference_hash:
        result["input_files"]["reference_sha256"] = reference_hash
    prepare_empty_directory(output)
    (output / "recovery-campaign.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: result[k] for k in ("status", "assessed_trials", "counts", "native_frontier_complete")}))
    return {"clean": 0, "violation": 1, "inconclusive": 2}[result["status"]]
