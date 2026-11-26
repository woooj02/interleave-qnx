"""Publisher-grounded recovery contracts for finite observation windows.

This checks supplied observations. It neither executes a target nor infers a
product's intended semantics. Sequence fences avoid cross-process wall clocks.
"""
import hashlib
import json
from pathlib import Path

MAX_SEQUENCE = (1 << 64) - 1
MODES = {"fresh-events", "latest-state", "buffered-events"}


def need(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(value):
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ValueError("Values must have a finite JSON representation") from error


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def sequence(value):
    need(type(value) is int and 0 <= value <= MAX_SEQUENCE, "Sequence must be an unsigned 64-bit integer")
    return value


def identity(value):
    need((type(value) is int and 0 <= value <= MAX_SEQUENCE) or
         (type(value) is str and 0 < len(value) <= 128), "Identity must be a nonempty string or uint64")
    return canonical(value)


def name(value):
    need(type(value) is str and 0 < len(value) <= 128, "Stream and consumer names must be nonempty strings")
    return value


def flow_key(record):
    return name(record.get("stream")), name(record.get("consumer"))


def records(value):
    need(isinstance(value, list) and len(value) <= 20000 and all(isinstance(r, dict) for r in value),
         "Observation groups must contain at most 20000 records")
    return value


def specifications(value):
    need(isinstance(value, dict) and type(value.get("schema_version")) is int and value["schema_version"] == 1 and
         value.get("kind") == "recovery-contract", "Expected a version-1 recovery-contract")
    need(set(value) <= {"schema_version", "kind", "flows"}, "Unknown recovery contract field")
    flows = {}
    declared = records(value.get("flows"))
    need(len(declared) <= 128, "A contract can assess at most 128 flows")
    for row in declared:
        need(set(row) <= {"stream", "consumer", "semantics", "resume_after", "delivery", "ordering", "isolated"}, "Unknown flow contract field")
        key = flow_key(row)
        need(key not in flows and row.get("semantics") in MODES, "Duplicate flow or unsupported semantics")
        need(type(row.get("isolated", False)) is bool, "isolated must be a boolean")
        if row["semantics"] == "latest-state":
            need("delivery" not in row and "ordering" not in row, "State semantics allow repeated/coalesced values, with nondecreasing versions")
        else:
            need(row.get("delivery") in {"at-most-once", "at-least-once", "exactly-once"} and
                 row.get("ordering") in {"in-order", "any-order"}, "Declare event delivery and ordering guarantees explicitly")
        if row["semantics"] == "buffered-events":
            need("resume_after" in row, "Buffered events require an explicit resume_after cursor (or null)")
            cursor = row["resume_after"]
            if cursor is not None:
                need(isinstance(cursor, dict) and set(cursor) == {"source_instance", "sequence"}, "Invalid resume cursor")
                identity(cursor["source_instance"])
                sequence(cursor["sequence"])
        else:
            need("resume_after" not in row, "A resume cursor applies only to buffered-events")
        flows[key] = row
    need(flows, "Declare at least one stream/consumer contract")
    return flows


class Window:
    def __init__(self, value):
        need(isinstance(value, dict) and type(value.get("schema_version")) is int and value["schema_version"] == 1 and
             value.get("kind") == "recovery-observation", "Expected a version-1 recovery-observation")
        need(set(value) <= {"schema_version", "kind", "publisher", "consumer", "provenance"}, "Unknown observation field")
        self.value = value
        publisher, consumer = value.get("publisher"), value.get("consumer")
        need(isinstance(publisher, dict) and isinstance(consumer, dict), "Separate publisher and consumer observations are required")
        need(set(publisher) == {"complete", "publications", "sessions"} and
             set(consumer) == {"complete", "deliveries"}, "Observation sections have missing or unknown fields")
        need(type(publisher["complete"]) is bool and type(consumer["complete"]) is bool,
             "Completeness must be declared explicitly by each observer")
        self.publisher_complete, self.consumer_complete = publisher["complete"], consumer["complete"]
        self.publications, self.versions, self.sessions, self.deliveries = {}, {}, {}, {}
        for row in records(publisher["publications"]):
            stream, source, seq = name(row.get("stream")), identity(row.get("source_instance")), sequence(row.get("sequence"))
            need("value" in row, "A publication must contain its observed value")
            key = stream, source, seq
            need(key not in self.publications, "Publisher commit identities must be unique")
            self.publications[key] = canonical(row["value"])
            self.versions.setdefault((stream, source), []).append(seq)
        for versions in self.versions.values():
            versions.sort()
        for row in records(publisher["sessions"]):
            key = flow_key(row)
            need(key not in self.sessions, "Select one assessment session per stream/consumer window")
            identity(row.get("session")); identity(row.get("source_instance"))
            need(("watermark" in row) != ("fence" in row), "A session needs either an exact watermark or a fence interval")
            self.sessions[key] = row
        for row in records(consumer["deliveries"]):
            key = flow_key(row)
            identity(row.get("session")); identity(row.get("source_instance")); sequence(row.get("sequence"))
            need("value" in row, "A delivery must contain the receiver's observed value")
            canonical(row["value"])
            self.deliveries.setdefault(key, []).append(row)

    def fence(self, session, versions):
        if "watermark" in session:
            value = session["watermark"]
            low = high = -1 if value is None else sequence(value)
            labels = ("exact publisher watermark", "exact publisher watermark")
        else:
            fence = session["fence"]
            need(isinstance(fence, dict) and set(fence) == {"lower", "upper"}, "Invalid publisher fence interval")
            low = -1 if fence["lower"] is None else sequence(fence["lower"])
            high = MAX_SEQUENCE if fence["upper"] is None else sequence(fence["upper"])
            labels = ("publisher lower fence", "publisher upper fence")
        need(low <= high, "Publisher fence interval is reversed")
        if self.publisher_complete:
            for bound in [low, high]:
                need(bound in {-1, MAX_SEQUENCE} or bound in versions, "Publisher fence lacks a committed-sample record")
            if versions:
                if high > versions[-1]:
                    high = versions[-1]
                    labels = (labels[0], "complete publisher ledger's final commit")
        need(low <= high or not versions, "Publisher fence lies outside the supplied complete ledger")
        return low, high, labels


def assess_flow(window, key, spec):
    issues, unknown = [], []
    result = dict(stream=key[0], consumer=key[1], semantics=spec["semantics"], violations=issues, uncertainties=unknown)
    session = window.sessions.get(key)
    if session is None:
        (issues if window.publisher_complete and window.consumer_complete else unknown).append(
            dict(rule="session_not_observed", detail="The declared receiver has no publisher-observed assessment session"))
        return result
    source = identity(session["source_instance"])
    versions = window.versions.get((key[0], source), [])
    low, high, labels = window.fence(session, versions)
    result["publisher_fence"] = dict(lower=None if low < 0 else low, upper=None if high < 0 else high)
    lower = dict(boundary=low, evidence=labels[0])
    upper = dict(boundary=high, evidence=labels[1])
    observed, seen, previous = [], set(), None
    for row in window.deliveries.get(key, []):
        seq = row["sequence"]
        if identity(row["session"]) != identity(session["session"]):
            issues.append(dict(rule="wrong_receiver_session", sequence=seq))
            continue
        if identity(row["source_instance"]) != source:
            issues.append(dict(rule="wrong_source_instance", sequence=seq))
            continue
        publication = window.publications.get((key[0], source, seq))
        if publication is None:
            (issues if window.publisher_complete else unknown).append(dict(rule="unmatched_publication", sequence=seq))
            continue
        if publication != canonical(row["value"]):
            issues.append(dict(rule="payload_changed", sequence=seq))
        if previous is not None and seq < previous and (spec["semantics"] == "latest-state" or spec["ordering"] == "in-order"):
            issues.append(dict(rule="sequence_reversed", sequence=seq, previous=previous))
        if seq in seen and spec.get("delivery") in {"at-most-once", "exactly-once"}:
            issues.append(dict(rule="duplicate_event", sequence=seq))
        observed.append(seq); seen.add(seq); previous = seq
    result.update(deliveries_observed=len(observed), publications_observed=len(versions))
    if not window.publisher_complete:
        unknown.append(dict(rule="publisher_window_incomplete"))
    if not window.consumer_complete:
        unknown.append(dict(rule="consumer_window_incomplete"))
    if not versions:
        unknown.append(dict(rule="no_publication_traffic"))
    mode = spec["semantics"]
    if mode == "buffered-events":
        cursor = spec["resume_after"]
        if cursor is not None and identity(cursor["source_instance"]) != source:
            unknown.append(dict(rule="resume_cursor_source_differs"))
            return result
        after = -1 if cursor is None else cursor["sequence"]
        repeated = sorted(seq for seq in seen if seq <= after)
        missing = sorted(seq for seq in versions if seq > after and seq not in seen)
        if repeated:
            issues.append(dict(rule="acknowledged_event_repeated", count=len(repeated), sequences=repeated[:16]))
        if missing and window.consumer_complete and window.publisher_complete and spec["delivery"] != "at-most-once":
            issues.append(dict(rule="buffered_events_missing", count=len(missing), sequences=missing[:16]))
    else:
        if observed:
            first = min(observed)
            if (first <= low if mode == "fresh-events" else first < low):
                issues.append(dict(rule="pre_fence_delivery", sequence=first,
                                   detail="Observed delivery precedes every permitted session boundary",
                                   publisher_fence=dict(lower=None if low < 0 else low, upper=None if high < 0 else high)))
            limit = first - 1 if mode == "fresh-events" else first
            if limit < upper["boundary"]:
                upper = dict(boundary=limit, evidence="delivered event requires an earlier fence" if mode == "fresh-events" else
                             "delivered state cannot precede its session fence", sequence=first)
        if mode == "fresh-events" and window.consumer_complete and window.publisher_complete and spec["delivery"] != "at-most-once":
            missing = [seq for seq in versions if seq not in seen]
            definitely_missing = [seq for seq in missing if seq > high]
            if definitely_missing:
                issues.append(dict(rule="required_event_missing", count=len(definitely_missing), sequences=definitely_missing[:16],
                                   detail="Required event is missing after every permitted session boundary"))
            if missing and max(missing) > lower["boundary"]:
                lower = dict(boundary=max(missing), evidence="an undelivered event must precede the fence", sequence=max(missing))
        if lower["boundary"] > upper["boundary"]:
            issues.append(dict(rule="no_consistent_session_fence", detail="No single publisher fence makes these observations valid",
                               contradiction=[dict(operator=">=", **lower), dict(operator="<=", **upper)]))
            result["fence_assessment"] = "impossible"
        else:
            result["consistent_fence"] = dict(lower=None if lower["boundary"] < 0 else lower["boundary"],
                                              upper=None if upper["boundary"] < 0 else upper["boundary"])
            ambiguous = lower["boundary"] > low or upper["boundary"] < high
            result["fence_assessment"] = "unresolved" if ambiguous else "valid_for_all_declared_fences"
            if ambiguous:
                unknown.append(dict(rule="session_fence_unresolved", detail="Some allowed publisher fences would violate the contract"))
        if mode == "latest-state" and versions and window.consumer_complete and window.publisher_complete and (not observed or observed[-1] != versions[-1]):
            issues.append(dict(rule="latest_state_not_observed", expected_sequence=versions[-1]))
    if not observed:
        eligible = bool(versions and (mode == "latest-state" or
                        (mode == "fresh-events" and versions[-1] > high) or
                        (mode == "buffered-events" and versions[-1] > after)))
        if eligible and window.consumer_complete and window.publisher_complete:
            issues.append(dict(rule="recovery_progress_missing", detail="No relevant committed sample reached the receiver in the completed window"))
        else:
            unknown.append(dict(rule="no_delivery_exercised", detail="An empty receiver trace does not establish recovery progress"))
    return result


def _local_assessment(observation, contract):
    flows, window = specifications(contract), Window(observation)
    outcomes = [assess_flow(window, key, spec) for key, spec in flows.items()]
    unknown_flows = set(window.sessions) | set(window.deliveries)
    uncertainties = [dict(rule="flow_without_contract", stream=k[0], consumer=k[1]) for k in sorted(unknown_flows - flows.keys())]
    unknown_streams = {key[0] for key in window.versions} - {key[0] for key in flows}
    uncertainties += [dict(rule="publication_stream_without_contract", stream=s) for s in sorted(unknown_streams)]
    violations = [dict(stream=r["stream"], consumer=r["consumer"], **v) for r in outcomes for v in r["violations"]]
    uncertainties += [dict(stream=r["stream"], consumer=r["consumer"], **u) for r in outcomes for u in r["uncertainties"]]
    status = "violation" if violations else "inconclusive" if uncertainties else "clean"
    return dict(schema_version=1, kind="recovery-assessment", status=status, flows=outcomes,
                violations=violations, uncertainties=uncertainties, observation_sha256=digest(observation),
                contract_sha256=digest(contract), checker_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                provenance=observation.get("provenance", {"kind": "supplied_observations"}),
                scope="One supplied observation window. No new target execution, scheduling coverage, wall-clock deadline or origin authentication is established.")


def _projection(window, key, spec):
    rows = window.deliveries.get(key, [])
    values = [(identity(row["source_instance"]), row["sequence"], canonical(row["value"])) for row in rows]
    if spec["semantics"] == "latest-state":
        return values[-1:]  # Repeated reads and coalesced intermediate state are equivalent.
    if spec["delivery"] == "at-most-once":
        return None  # Different permitted delivery subsets are not evidence of interference.
    if spec["delivery"] == "at-least-once":
        values = list(dict.fromkeys(values))
    return sorted(values) if spec["ordering"] == "any-order" else values


def assess(observation, contract, reference=None):
    result = _local_assessment(observation, contract)
    flows = specifications(contract)
    isolated = [key for key, spec in flows.items() if spec.get("isolated", False)]
    need(reference is None or isolated, "Declare isolated flows when supplying a reference")
    result["isolation"] = []
    if isolated and reference is None:
        result["uncertainties"].append(dict(rule="isolation_reference_missing"))
    elif isolated:
        baseline = _local_assessment(reference, contract)
        result["reference"] = dict(observation_sha256=digest(reference), local_status=baseline["status"],
                                   provenance=baseline["provenance"])
        if baseline["status"] != "clean":
            result["uncertainties"].append(dict(rule="reference_not_clean", detail="The reference must establish the same local contracts"))
        else:
            current, before = Window(observation), Window(reference)
            input_hashes = {}
            def inputs(window, stream, label):
                key = label, stream
                if key not in input_hashes:
                    input_hashes[key] = digest(sorted((source, seq, value) for (s, source, seq), value in window.publications.items() if s == stream))
                return input_hashes[key]
            for key in isolated:
                item = dict(stream=key[0], consumer=key[1], violations=[], uncertainties=[])
                if not current.publisher_complete or not current.consumer_complete:
                    item["uncertainties"].append(dict(rule="isolation_window_incomplete"))
                elif inputs(current, key[0], "current") != inputs(before, key[0], "reference"):
                    item["uncertainties"].append(dict(rule="isolation_inputs_differ",
                        detail="Receiver changes are not attributed to recovery when publisher inputs differ"))
                elif key not in current.sessions:
                    item["uncertainties"].append(dict(rule="isolated_receiver_window_missing"))
                else:
                    if identity(current.sessions[key]["source_instance"]) != identity(before.sessions[key]["source_instance"]):
                        item["violations"].append(dict(rule="isolated_source_binding_changed",
                            detail="The receiver declared unaffected changed its publisher incarnation binding"))
                    ranges = []
                    for window in (before, current):
                        session = window.sessions[key]
                        versions = window.versions.get((key[0], identity(session["source_instance"])), [])
                        ranges.append(window.fence(session, versions)[:2])
                    (a, b), (c, d) = ranges
                    if b < c or d < a:
                        item["violations"].append(dict(rule="isolated_subscription_fence_changed",
                            reference_fence=dict(lower=a, upper=b), observed_fence=dict(lower=c, upper=d),
                            detail="A receiver declared unaffected changed its publisher-established subscription cutoff"))
                    elif not (a == b == c == d):
                        item["uncertainties"].append(dict(rule="isolated_fence_unresolved",
                            detail="Overlapping uncertain fences do not establish an unchanged subscription cutoff"))
                    old, new = _projection(before, key, flows[key]), _projection(current, key, flows[key])
                    item["projection"] = "subscription-fence-only" if old is None else "terminal-state" if flows[key]["semantics"] == "latest-state" else "required-event-history"
                    if old is not None and old != new:
                        item["violations"].append(dict(rule="isolated_observable_output_changed",
                            reference_projection_sha256=digest(old), observed_projection_sha256=digest(new),
                            detail="The flow's semantic output changed for identical publisher inputs"))
                item["status"] = "violation" if item["violations"] else "inconclusive" if item["uncertainties"] else "clean"
                result["isolation"].append(item)
                for group in ("violations", "uncertainties"):
                    result[group].extend(dict(stream=key[0], consumer=key[1], **finding) for finding in item[group])
    result["status"] = "violation" if result["violations"] else "inconclusive" if result["uncertainties"] else "clean"
    if reference is not None:
        result["scope"] = "Supplied windows and the declared isolated-flow relation. No new target execution, fault-causality attribution, deadline or record-origin authentication is established."
    return result
