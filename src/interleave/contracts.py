"""Check observed behavior against a publisher-side oracle."""


def violations(trial: dict) -> list[dict]:
    if trial["status"] != "complete":
        return []  # A partial execution is not evidence of a clean result.
    data = trial["observations"]
    if trial["scenario"] == "registry":
        issues = []
        if data["preparations"] != 1:
            issues.append({"rule": "single_preparation", "detail": "Preparation count differs from one"})
        if data["remaining_active_logs"]:
            issues.append({"rule": "recovery_complete", "detail": "A transaction log remains active"})
        return issues
    boundary = data["publisher_boundary"]
    publications = {}
    for publication in data["publications"]:
        key = (publication["source_instance"], publication["sequence"])
        if key in publications and publications[key] != publication["value"]:
            raise ValueError("Conflicting publisher records for the same source sequence")
        publications[key] = publication["value"]
    boundaries = {}
    for captured in data.get("publisher_boundaries", [boundary]):
        boundary_key = (captured["source_instance"], captured["sequence"])
        if boundary_key not in publications:
            raise ValueError("Publisher boundary lacks a matching committed-sample record")
        session = captured.get("gateway_session", 1)
        if session in boundaries and boundary_key != (boundaries[session]["source_instance"], boundaries[session]["sequence"]):
            raise ValueError("Conflicting publisher boundaries for the same session")
        boundaries[session] = captured
    if not boundaries:
        raise ValueError("Publisher boundary evidence is missing")
    required_session = boundary.get("gateway_session", 1)
    if required_session not in boundaries:
        raise ValueError("Publisher boundary does not identify a recorded session")
    issues = []
    fresh_delivered = False
    for sample in data["consumer_samples"]:
        session = sample.get("gateway_session", required_session)
        if session not in boundaries:
            raise ValueError("Consumer session lacks a direct publisher boundary")
        boundary = boundaries[session]
        key = (sample["source_instance"], sample["sequence"])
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

