"""Compare finite service observations without implying schedule coverage."""
import hashlib
import json

from .artifacts import reserve_empty_directory
from .recovery import Window, assess, digest, identity, need, specifications
from .recovery_cli import document
from .review import web_safe, write_snapshot


def _inputs(window):
    return digest(sorted((*key, payload) for key, payload in window.publications.items()))


def _sessions(window, specs):
    contexts = []
    for key, spec in sorted(specs.items()):
        session = window.sessions.get(key)
        if session is None:
            return None
        source = identity(session["source_instance"])
        # A resume cursor or matched isolation reference already fixes the
        # logical boundary. Otherwise, moving the fence can hide lost events.
        fence = None
        if spec["semantics"] != "buffered-events" and not spec.get("isolated"):
            fence = window.fence(session, window.versions.get((key[0], source), []))[:2]
        contexts.append([*key, source, fence])
    return contexts


def assess_pair(before, candidate, contract, reference=None):
    specs = specifications(contract)
    left, right = Window(before), Window(candidate)
    first, second = assess(before, contract, reference), assess(candidate, contract, reference)
    matching_inputs = _inputs(left) == _inputs(right)
    matching_sessions = _sessions(left, specs) == _sessions(right, specs)
    complete = all((left.publisher_complete, left.consumer_complete,
                    right.publisher_complete, right.consumer_complete))
    reason = ("publisher_inputs_differ" if not matching_inputs else
              "session_context_differs" if not matching_sessions else
              "observation_window_incomplete" if not complete else
              "baseline_contains_no_violation" if first["status"] != "violation" else
              "candidate_inconclusive" if second["status"] == "inconclusive" else
              "candidate_still_violates_contract" if second["status"] == "violation" else
              "same_contract_and_inputs_pass_in_candidate_window")
    code = (0 if reason == "same_contract_and_inputs_pass_in_candidate_window" else
            1 if reason == "candidate_still_violates_contract" else 2)
    return dict(schema_version=1, kind="recovery-window-comparison",
                status={0:"observed_repair", 1:"candidate_violation", 2:"inconclusive"}[code],
                exit_code=code, reason=reason, before=first, candidate=second,
                matching_publisher_inputs=matching_inputs, matching_session_context=matching_sessions,
                publisher_inputs_sha256=dict(before=_inputs(left), candidate=_inputs(right)),
                context_sha256=digest(dict(contract=contract, reference=reference)),
                scope="Two supplied finite observation windows under one declared contract. No systematic schedule coverage, new target execution or record-origin authentication.")


def compare_windows(before_path, candidate_path, contract_path, output, reference_path=None):
    documents, raw_files, hashes = {}, {}, {}
    paths = dict(before=before_path, candidate=candidate_path, contract=contract_path)
    if reference_path is not None:
        paths["reference"] = reference_path
    for name, path in paths.items():
        raw = path.read_bytes()
        value, expected = document(path)
        need(hashlib.sha256(raw).hexdigest() == expected, "Comparison input changed while reading")
        documents[name], raw_files[name+".json"], hashes[name+".json"] = value, raw, expected
    result = assess_pair(documents["before"], documents["candidate"], documents["contract"], documents.get("reference"))
    result["input_files_sha256"] = hashes
    result["review_entry"] = "review/index.html"
    with reserve_empty_directory(output):
        for name, raw in raw_files.items():
            with (output/name).open("xb") as stream:
                stream.write(raw)
        receipt=(json.dumps(result,indent=2)+"\n").encode()
        evidence=dict(raw_files,**{"recovery-comparison.json":receipt})
        evidence_hashes={name:hashlib.sha256(raw).hexdigest() for name,raw in evidence.items()}
        data=dict(kind="recovery-window-review",schema_version=1,platform="supplied-observations",
                  comparison=result,observations=documents,evidence_sha256=evidence_hashes,
                  audit=dict(passed=True,artifacts_sha256=evidence_hashes,
                             scope="Recomputed finite-window assessments and comparison checks. No schedule coverage, record-origin authentication or new target execution."))
        write_snapshot(web_safe(data),evidence,output/"review","window_review.js")
        (output/"recovery-comparison.json").write_bytes(receipt)
    print(json.dumps({key:result[key] for key in ("status", "exit_code", "reason", "scope", "review_entry")}))
    return result["exit_code"]
