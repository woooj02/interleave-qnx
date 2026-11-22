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
    if failure:
        trial = report.get("reduction", {}).get("trial", failure["trial"])
        names = ["activation", "forwarder", "publisher"] if report["scenario"] == "gateway" else ["proxy 0", "proxy 1"]
        lines = []
        for i, decision in enumerate(trial["decisions"]):
            cells = [f"<td>{i}</td>"]
            for actor in range(len(names)):
                label = escape(decision["checkpoint"]) if actor == decision["actor"] else ""
                cells.append(f"<td class='{'event' if label else ''}'>{label}</td>")
            lines.append("<tr>" + "".join(cells) + "</tr>")
        headings = "<th>Grant</th>" + "".join(f"<th>{escape(n)}</th>" for n in names)
        detail = (f"<h2>Counterexample on trial {failure['trial_number']}</h2>"
                  f"<p>First failing bound: {failure['bound']}. Gate established: "
                  f"{report.get('search_necessity_gate', False)}.</p>"
                  f"<pre>{escape(json.dumps(failure['violations'], indent=2))}</pre>"
                  f"<table><thead><tr>{headings}</tr></thead><tbody>{''.join(lines)}</tbody></table>"
                  f"<h2>Publisher and consumer evidence</h2><pre>{escape(json.dumps(trial['observations'], indent=2))}</pre>")
    reduction = report.get("reduction")
    if reduction:
        detail += "<h2>Verified reduction</h2><pre>" + escape(json.dumps(
            {key: reduction[key] for key in ["status", "before", "after", "candidates_rechecked", "failure_rule", "minimality"]},
            indent=2)) + "</pre>"
    title = f"Interleave — {report['scenario']} / {report['variant']}"
    html = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>
<style>body{{font:16px system-ui,sans-serif;max-width:1040px;margin:40px auto;padding:0 20px;color:#18232f}}
table{{border-collapse:collapse;width:100%;margin:20px 0}}td,th{{border:1px solid #cbd5df;padding:10px;text-align:left}}
th{{background:#edf2f7}}.event{{background:#dceefc}}pre{{background:#f3f6f8;padding:16px;overflow:auto}}
.status{{padding:16px;background:#edf2f7;border-left:5px solid #286da8}}small{{color:#526171}}</style>
<h1>{escape(title)}</h1><p class="status">{escape(report['status'])} · {escape(report['platform'])}</p>
<p>This report describes the executed adapter and declared bounds. Host-threaded results are not QNX target execution.</p>
<p>The host gateway fixture begins after a modeled restart; it does not kill or restart system processes.</p>
<h2>Search coverage</h2><table><thead><tr><th>k</th><th>Status</th><th>Trials</th><th>Valid orders</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table><p>Total trials: {report['total_trials']}. No unknown total-order denominator is implied.</p>
{detail}<h2>Configured limits</h2><pre>{escape(json.dumps(report['bounds'], indent=2))}</pre>
<p>Completion policy: <code>{escape(report['completion_policy'])}</code>.</p>
<small>Raw observations are retained in report.json. A complete bounded search is not a proof about arbitrary executions.</small>
</html>"""
    (directory / "report.html").write_text(html)


def write_replay_report(directory: Path, report: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "replay.json").write_text(json.dumps(report, indent=2) + "\n")
    rows = []
    for attempt in report["trials"]:
        trial = attempt["trial"]
        rows.append(f"<tr><td>{attempt['attempt']}</td><td>{escape(trial['status'])}</td>"
                    f"<td>{attempt['reproduced']}</td><td>{len(trial['decisions'])}</td>"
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

