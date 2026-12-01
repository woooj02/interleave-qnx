"""Self-contained, offline-readable campaign report."""
from html import escape
import json
from pathlib import Path


def write_report(directory: Path, report: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    failure = report.get("failure")
    rows = []
    for level in report.get("levels", []):
        rows.append(f"<tr><td>{level['preemption_bound']}</td><td>{escape(level['status'])}</td>"
                    f"<td>{level['trials']}</td><td>{level['valid_orders']}</td></tr>")
    detail = "<p>No counterexample in the completed scope. Check the search status and bounds.</p>"
    presented = report.get("reduction", {}).get("trial", failure["trial"]) if failure else report.get("sample_passing_trial")
    if presented:
        trial = presented
        harm = ""
        if failure:
            for issue in failure["violations"]:
                if issue["rule"] != "freshness" or issue["sequence"] > issue["watermark"]:
                    continue
                matching = [sample for sample in trial["observations"].get("consumer_samples", [])
                            if sample["sequence"] == issue["sequence"] and
                            sample.get("gateway_session", 1) == issue.get("gateway_session", 1) and sample.get("processes_alive")]
                if matching:
                    harm = (f"<p class='harm'>Historical value {matching[0]['value']} was accepted as fresh while all three processes were alive. "
                            f"Sequence {issue['sequence']} ≤ publisher watermark {issue['watermark']}.</p>")
                    break
        names = {"gateway": ["activation", "forwarder", "publisher"], "registry": ["proxy 0", "proxy 1"],
                 "coid": ["death notification", "reconnector"],
                 "notify": ["IMU publisher", "IMU reader"]}[report["scenario"]]
        if report["scenario"] == "notify" and failure and any(v["rule"] == "notified_delivery" for v in failure["violations"]):
            harm = ("<p class='harm'>The reading was already stored when the reader armed ionotify. The resource manager "
                    "reported nothing ready and sent no pulse, so a blocking reader would wait indefinitely.</p>")
        if report["scenario"] == "coid":
            harm = ("<p class='harm'>The replacement server still answers an independent probe, but the client's kernel connection is gone.</p>"
                    if failure and any(v["rule"] == "live_connection" for v in failure["violations"]) else "")
        if report["scenario"] == "gateway" and report.get("restart_kind") == "process":
            names.append("consumer observer")
        lines = []
        for i, decision in enumerate(trial["decisions"]):
            for fault in trial.get("fault_decisions", []):
                if fault["placement_grant"] == i:
                    role = "Server endpoint" if report["scenario"] == "coid" else "Gateway"
                    lines.append(f"<tr class='fault'><td>Fault</td><td colspan='{len(names)}'>{role} terminated and replaced: "
                                 f"instance {fault['retired_incarnation']} → {fault['replacement_incarnation']}; "
                                 "fault placement adds no preemption.</td></tr>")
            cells = [f"<td>{i}</td>"]
            for actor in range(len(names)):
                label = escape(decision["checkpoint"]) if actor == decision["actor"] else ""
                if actor == decision["actor"] and "incarnation" in decision:
                    label += f" <small>instance {decision['incarnation']}</small>"
                if actor == 3:
                    accepted = [sample for sample in trial["observations"].get("consumer_samples", [])
                                if sample.get("coordinator_grant") == i]
                    label = "<br>".join(escape(f"seq {sample['sequence']} · value {sample['value']} · "
                                               f"{'all processes alive' if sample.get('processes_alive') else 'health not established'}")
                                           for sample in accepted)
                cells.append(f"<td class='{'event' if label else ''}'>{label}</td>")
            lines.append("<tr>" + "".join(cells) + "</tr>")
        headings = "<th>Grant</th>" + "".join(f"<th>{escape(n)}</th>" for n in names)
        introduction = (f"<h2>Counterexample on trial {failure['trial_number']}</h2>"
                        f"<p>First failing bound: {failure['bound']}. Gate established: "
                        f"{report.get('search_necessity_gate', False)}.</p>"
                        f"<details><summary>Violated rules and raw evidence</summary><pre>{escape(json.dumps(failure['violations'], indent=2))}</pre></details>" if failure else
                        "<h2>One observed passing execution</h2><p>The example below is one checked execution; coverage is reported separately.</p>")
        detail = (harm + introduction +
                  f"<table><thead><tr>{headings}</tr></thead><tbody>{''.join(lines)}</tbody></table>"
                  f"<details><summary>Contract observations</summary><pre>{escape(json.dumps(trial['observations'], indent=2))}</pre></details>")
    if report.get("inconclusive_trial"):
        incomplete = report["inconclusive_trial"]
        detail += "<h2>Incomplete trial</h2><pre>" + escape(json.dumps(
            {key: incomplete[key] for key in ("status", "control_error", "transport_error", "oracle_error", "trace_available")
             if key in incomplete}, indent=2)) + "</pre>"
    reduction = report.get("reduction")
    if reduction:
        detail += "<h2>Verified reduction</h2><pre>" + escape(json.dumps(
            {key: reduction[key] for key in ["status", "before", "after", "candidates_rechecked", "failure_rule", "minimality"]},
            indent=2)) + "</pre>"
    if failure and trial.get("fault_decisions"):
        detail += "<h2>Executed process faults</h2><pre>" + escape(json.dumps(trial["fault_decisions"], indent=2)) + "</pre>"
    if report.get("fault_search"):
        detail += "<h2>Restart placement coverage</h2><pre>" + escape(json.dumps(
            [{"k": level["preemption_bound"], "placements": level["placements"]}
             for level in report["levels"]], indent=2)) + "</pre>"
    if report["platform"] == "host-threaded":
        execution_note = "The host gateway fixture begins after a modeled restart; it does not kill or restart system processes."
    elif report["platform"] == "posix-process":
        execution_note = "Real Linux processes and shared memory were exercised. QNX target execution is not established by this result."
    else:
        execution_note = "This run records QNX messaging and separate worker processes; inspect its target identity and source manifest in the raw report."
    title = f"Interleave — {report['scenario']} / {report['variant']}"
    status_color = "#b42318" if report["status"] == "failure" else "#16804a" if report["status"] == "clean_within_bounds" else "#a26317"
    html = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>
<style>body{{font:16px system-ui,sans-serif;max-width:1040px;margin:40px auto;padding:0 20px;color:#18232f}}
table{{border-collapse:collapse;width:100%;margin:20px 0}}td,th{{border:1px solid #cbd5df;padding:10px;text-align:left}}
td{{overflow-wrap:anywhere}}.fault{{background:#fff0d6}}.harm{{background:#ffe7e7;border-left:5px solid #b42318;padding:18px;font-weight:600}}
th{{background:#edf2f7}}.event{{background:#dceefc}}pre{{background:#f3f6f8;padding:16px;overflow:auto}}
.status{{padding:16px;background:#edf2f7;border-left:5px solid {status_color}}}small{{color:#526171}}</style>
<h1>{escape(title)}</h1><p class="status">{escape(report['status'])} · {escape(report['platform'])}</p>
<p>{escape(execution_note)}</p>
<h2>Search coverage</h2><table><thead><tr><th>k</th><th>Status</th><th>Trials</th><th>Valid orders</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table><p>Total trials: {report['total_trials']}. No unknown total-order denominator is implied.</p>
<p>Valid orders are completed schedules, including schedules that violate a contract.</p>
{detail}<h2>Configured limits</h2><pre>{escape(json.dumps(report['bounds'], indent=2))}</pre>
<p>Completion policy: <code>{escape(report['completion_policy'])}</code>.</p>
<p>Full search and reduction observations are retained in trials.jsonl when run through the CLI.</p>
<small>Raw observations are retained in report.json. A complete bounded search is not a proof about arbitrary executions.</small>
</html>"""
    (directory / "report.html").write_text(html)


def write_replay_report(directory: Path, report: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "replay.json").write_text(json.dumps(report, indent=2) + "\n")
    rows = []
    for attempt in report["trials"]:
        trial = attempt["trial"]
        grants = str(len(trial["decisions"])) if trial.get("trace_available", True) else "unavailable"
        rows.append(f"<tr><td>{attempt['attempt']}</td><td>{escape(trial['status'])}</td>"
                    f"<td>{attempt['reproduced']}</td><td>{grants}</td>"
                    f"<td>{trial['duration_seconds']:.4f}</td></tr>")
    summary = {key: value for key, value in report.items() if key != "trials"}
    title = f"Interleave replay — {report['scenario']} / {report['variant']}"
    html = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>
<style>body{{font:16px system-ui,sans-serif;max-width:1040px;margin:40px auto;padding:0 20px;color:#18232f}}
table{{border-collapse:collapse;width:100%;margin:20px 0}}td,th{{border:1px solid #cbd5df;padding:10px;text-align:left}}
th,pre{{background:#edf2f7}}pre{{padding:16px;overflow:auto}}</style>
<h1>{escape(title)}</h1><p><strong>{escape(report['reproduction_rate'])}</strong> attempts
reproduced <code>{escape(report['failure_rule'])}</code> on {escape(report['platform'])}.</p>
<p>Each attempt resets the scenario. Inconclusive attempts remain in the denominator.
The rate describes these replay attempts; host execution does not establish QNX execution.</p>
<table><thead><tr><th>Attempt</th><th>Trial status</th><th>Same predicate</th><th>Grants</th><th>Seconds</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table><h2>Replay configuration and counts</h2>
<pre>{escape(json.dumps(summary, indent=2))}</pre>
<p>Raw per-attempt observations and decisions are retained in replay.json.</p></html>"""
    (directory / "replay.html").write_text(html)


def write_comparison(directory: Path, before: dict, after: dict, summary: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    data = {"schema_version": 1, **summary, "bounds": before["bounds"],
            "before_levels": before["levels"], "after_levels": after["levels"],
            "before_trials": before["total_trials"], "after_trials": after["total_trials"],
            "checker_sha256": before.get("checker_sha256")}
    (directory / "comparison.json").write_text(json.dumps(data, indent=2) + "\n")
    confirmed = summary["repair_confirmed_within_bounds"]
    title = f"Interleave comparison — {summary['scenario']}"
    cards = []
    for label, report in (("Baseline", before), ("Candidate", after)):
        cards.append(f"<section><h2>{label}</h2><strong>{escape(report['status'])}</strong>"
                     f"<p>{report['total_trials']} attempted trials</p><pre>"
                     f"{escape(json.dumps(report['levels'], indent=2))}</pre></section>")
    html = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>
<style>body{{font:16px system-ui,sans-serif;max-width:1100px;margin:40px auto;padding:0 20px;color:#18232f}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:20px}}
section{{background:#edf2f7;padding:20px;border-radius:8px}}pre{{overflow:auto;font-size:13px}}
.result{{padding:18px;border-left:5px solid {'#16804a' if confirmed else '#a26317'};background:#edf2f7}}</style>
<h1>{escape(title)}</h1><p class="result">{'Repair confirmed within the declared bounds' if confirmed else 'Repair not confirmed'}
 · {escape(summary['platform'])}</p>
<p>Scenario, contracts, completion policy, fault domain, and configured bounds match.
A baseline without a recorded violation cannot establish a repair.</p>
<div class="cards">{''.join(cards)}</div><h2>Comparison evidence</h2>
<pre>{escape(json.dumps(data, indent=2))}</pre>
<p>This comparison covers the completed declared scope; it does not prove arbitrary executions safe.</p></html>"""
    (directory / "comparison.html").write_text(html)


def write_scheduler_report(directory: Path, report: dict) -> None:
    def value(item):
        return "—" if item is None else escape(str(item))
    rows = []
    for method, summary in report["summary"].items():
        rows.append(f"<tr><th scope='row'>{escape(method)}</th><td>{summary['discovery_rate']}</td>"
                    f"<td>{value(summary['first_failure_trials_p50_when_found'])}</td>"
                    f"<td>{summary['no_discovery_runs']}</td><td>{summary['bounded_clean_runs']}</td>"
                    f"<td>{summary['sampled_without_violation_runs']}</td>"
                    f"<td>{summary['elapsed_p50_seconds_all_runs'] * 1000:.2f}</td></tr>")
    links = []
    for block in report["blocks"]:
        prefix = f"repeat-{block['repetition']:03d}/{block['method']}/"
        links.append(f"<li>Repeat {block['repetition'] + 1}, {escape(block['method'])}: "
                     f"{escape(block['status'])} · <a href='{prefix}block.json'>summary</a> · "
                     f"<a href='{prefix}trials.jsonl'>all trials</a></li>")
    identity = report["identity"]
    title = f"Scheduler comparison — {identity['scenario']} / {identity['variant']}"
    html = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>
<style>body{{font:16px system-ui,sans-serif;max-width:1150px;margin:36px auto;padding:0 20px;color:#18232f}}
.table{{overflow:auto}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{text-align:left;padding:12px;border-bottom:1px solid #dce3ea}}
.scope{{background:#edf2f7;border-left:4px solid #3568a8;padding:18px}}pre{{overflow:auto;font-size:13px}}li{{margin:8px 0}}</style>
<h1>{escape(title)}</h1><p>{escape(identity['platform'])} · {escape(identity['target']['release'])} · retained controlled executions</p>
<p class="scope">{escape(report['scope'])}</p>
<div class="table"><table><caption>First-hit medians include only runs that found a violation. No-discovery runs remain in their own denominator.</caption>
<thead><tr><th>Method</th><th>Discoveries</th><th>Median trials when found</th><th>No discovery</th><th>Bounded clean</th><th>Sampled without violation</th><th>Median elapsed, all runs (ms)</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
<p>Sampling without a violation does not establish bounded coverage. Random sampling is uniform over eligible actors under the configured cap, not over whole schedules. This experiment does not measure uncontrolled OS stress testing.</p>
<p><a href="report.json">Raw comparison</a> · <a href="audit.json">Independent consistency audit</a> · <a href="warmup.jsonl">Retained warm-ups</a></p>
<details><summary>Matched configuration and target provenance</summary><pre>{escape(json.dumps({'configuration': report['configuration'], 'identity': identity}, indent=2))}</pre></details>
<details><summary>Every method run and journal</summary><ul>{''.join(links)}</ul></details></html>"""
    (directory / "report.html").write_text(html)

