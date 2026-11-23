"""Check observed behavior against a publisher-side oracle."""


def _object(value, label):
    if not isinstance(value, dict):
        raise ValueError(label + " must be an observation object")
    return value


def _records(value, label):
    if not isinstance(value, list) or any(not isinstance(record, dict) for record in value):
        raise ValueError(label + " must be a list of observation objects")
    return value


def _uint(value, label, minimum=0):
    if type(value) is not int or not minimum <= value <= (1 << 64) - 1:
        raise ValueError(label + " must be a full-width unsigned integer")
    return value


def _identity(record, label):
    _object(record, label)
    return (_uint(record.get("source_instance"), label + " source"),
            _uint(record.get("sequence"), label + " sequence"))


def _payload(record, label):
    identity = _identity(record, label)
    value = record.get("value")
    if type(value) is not int or not -(1 << 63) <= value < (1 << 63):
        raise ValueError(label + " payload must be a signed 64-bit integer")
    return identity


def _session(record):
    return _uint(record.get("gateway_session", 1), "Gateway session", 1)


def violations(trial: dict) -> list[dict]:
    _object(trial, "Trial")
    if not isinstance(trial.get("status"), str) or not trial["status"]:
        raise ValueError("Trial status must identify its execution outcome")
    if trial["status"] != "complete":
        return []  # A partial execution is not evidence of a clean result.
    if trial.get("scenario") not in {"gateway", "registry"}:
        raise ValueError("Unsupported contract scenario")
    data = _object(trial.get("observations"), "Contract observations")
    if trial["scenario"] == "registry":
        preparations = _uint(data.get("preparations"), "Registry preparation count")
        remaining = _uint(data.get("remaining_active_logs"), "Registry active-log count")
        issues = []
        if preparations != 1:
            issues.append({"rule": "single_preparation", "detail": "Preparation count differs from one"})
        if remaining:
            issues.append({"rule": "recovery_complete", "detail": "A transaction log remains active"})
        return issues
    boundary = _object(data.get("publisher_boundary"), "Publisher boundary")
    primary_key = _identity(boundary, "Publisher boundary")
    publications = {}
    for publication in _records(data.get("publications"), "Publisher records"):
        key = _payload(publication, "Publisher record")
        if key in publications and publications[key] != publication["value"]:
            raise ValueError("Conflicting publisher records for the same source sequence")
        publications[key] = publication["value"]
    boundaries = {}
    for captured in _records(data.get("publisher_boundaries", [boundary]), "Publisher boundaries"):
        boundary_key = _identity(captured, "Publisher boundary")
        if boundary_key not in publications:
            raise ValueError("Publisher boundary lacks a matching committed-sample record")
        session = _session(captured)
        if "publisher_occurrence" in captured:
            _uint(captured["publisher_occurrence"], "Publisher capture occurrence")
        if session in boundaries and boundary_key != (boundaries[session]["source_instance"], boundaries[session]["sequence"]):
            raise ValueError("Conflicting publisher boundaries for the same session")
        boundaries[session] = captured
    if not boundaries:
        raise ValueError("Publisher boundary evidence is missing")
    required_session = _session(boundary)
    if required_session not in boundaries:
        raise ValueError("Publisher boundary does not identify a recorded session")
    captured = boundaries[required_session]
    if primary_key != (captured["source_instance"], captured["sequence"]):
        raise ValueError("Publisher boundary summary conflicts with the captured session")
    if "publisher_occurrence" in boundary:
        _uint(boundary["publisher_occurrence"], "Publisher capture occurrence")
        if "publisher_occurrence" in captured and boundary["publisher_occurrence"] != captured["publisher_occurrence"]:
            raise ValueError("Publisher boundary summary conflicts with the capture occurrence")
    issues = []
    fresh_delivered = False
    for sample in _records(data.get("consumer_samples"), "Consumer samples"):
        key = _payload(sample, "Consumer sample")
        if "gateway_session" not in sample and (required_session != 1 or len(boundaries) != 1):
            raise ValueError("Consumer sample lacks an unambiguous gateway session")
        session = _session(sample)
        if "processes_alive" in sample and type(sample["processes_alive"]) is not bool:
            raise ValueError("Consumer process-health evidence must be boolean")
        if session not in boundaries:
            raise ValueError("Consumer session lacks a direct publisher boundary")
        boundary = boundaries[session]
        if key not in publications or publications[key] != sample["value"]:
            issues.append({"rule": "payload_identity", "detail": "Consumer bytes differ from publisher ledger"})
        fresh = (sample["source_instance"] == boundary["source_instance"]
                 and sample["sequence"] > boundary["sequence"])
        if not fresh:
            issues.append({"rule": "freshness", "detail": "Historical or wrong-source sample accepted as fresh",
                           "sequence": sample["sequence"], "watermark": boundary["sequence"],
                           "gateway_session": session})
        fresh_delivered |= fresh and session == required_session
    if not fresh_delivered:
        issues.append({"rule": "fresh_progress", "detail": "No post-boundary sample reached the consumer"})
    return issues

