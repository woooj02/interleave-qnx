"""Compare audited test campaigns under the same declared execution scope."""
import html
import json
import os
from pathlib import Path
from urllib.parse import quote
from .artifacts import prepare_empty_directory
from .sync import SyncCampaign
from .sync_audit import audit
from .sync_contract import need, same


def load(path):
    data = path.read_bytes()
    report = json.loads(data)
    audit(path)
    need(path.read_bytes() == data, "Comparison report changed during audit")
    return report


def compare(before_path, after_path, output=None):
    before, after = load(before_path), load(after_path)
    campaigns = [SyncCampaign(**report["bounds"]).__dict__ for report in (before, after)]
    scopes = [{k: v for k, v in c.items() if k not in {"program", "variant"}} for c in campaigns]
    need(same(*scopes), "Comparison requires the same worker count, inputs, assertions and search bounds")
    trials = [(r.get("failure") or {}).get("trial") or r.get("inconclusive_trial") or r.get("sample_passing_trial") for r in (before, after)]
    need(all(trials), "Comparison lacks executed application identity")
    a, b = trials
    need(same(a.get("target"), b.get("target")) and a.get("target", {}).get("system") == "QNX" and
         a.get("target", {}).get("release", "").startswith("8.") and
         all(same(a["identity"][key], b["identity"][key]) for key in ("preload", "coordinator")),
         "Comparison requires the same QNX target and adapter binaries")
    failed = before["status"] == "failure"
    repaired = failed and after["status"] == "clean_within_bounds"
    result = dict(schema_version=1, baseline_contains_violation=failed, repair_confirmed_within_bounds=repaired,
                  before=before["status"], after=after["status"], max_preemptions=campaigns[0]["max_preemptions"],
                  before_trials=before["total_trials"], after_trials=after["total_trials"],
                  scope="Same declared worker/test contract and bounded ordering scope; stored campaign comparison, no new target execution")
    if output is not None:
        prepare_empty_directory(output)
        (output / "comparison.json").write_text(json.dumps(result, indent=2) + "\n")
        pages = [p.with_suffix(".html") if p.with_suffix(".html").is_file() else p for p in (before_path, after_path)]
        links = [quote(os.path.relpath(p.resolve(), output.resolve()), safe="/") for p in pages]
        title = "The repair passed the bounded search" if repaired else "The repair is not confirmed"
        escape = html.escape
        (output / "comparison.html").write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Interleave · Repair comparison</title>
<style>body{{margin:0;background:#101311;color:#e7ece4;font:17px/1.6 system-ui}}main{{max-width:900px;margin:auto;padding:40px 24px}}h1{{font-size:clamp(30px,5vw,52px);line-height:1.1}}a{{color:#c2ef86}}table{{width:100%;text-align:left;border-collapse:collapse}}td,th{{padding:16px 8px;border-bottom:1px solid #344138}}small,p{{color:#b2c4b6}}</style>
<main><small>INTERLEAVE · QNX 8 · REPAIR CHECK</small><h1>{title}</h1><table><tr><th>Campaign</th><th>Result</th><th>Search trials</th></tr><tr><td>Baseline</td><td>{escape(before['status'].replace('_',' '))}</td><td>{before['total_trials']}</td></tr><tr><td>Candidate</td><td>{escape(after['status'].replace('_',' '))}</td><td>{after['total_trials']}</td></tr></table><p>Switch limit: k={result['max_preemptions']}. Both campaigns use the same workers, inputs, declared test assertions and adapter.</p><p>Review candidate source changes with the witness. Coverage applies to the declared execution scope.</p><p><a href="{escape(links[0],quote=True)}">Baseline report</a> · <a href="{escape(links[1],quote=True)}">Candidate report</a> · <a href="comparison.json">Comparison data</a></p></main></html>''')
    code = 0 if repaired else 1 if failed and after["status"] == "failure" else 2
    return result, code
