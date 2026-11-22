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
    publications = {(x["source_instance"], x["sequence"]): x["value"] for x in data["publications"]}
    boundary_key = (boundary["source_instance"], boundary["sequence"])
    if boundary_key not in publications:
        raise ValueError("Publisher boundary lacks a matching committed-sample record")
    issues = []
    fresh_delivered = False
    for sample in data["consumer_samples"]:
        key = (sample["source_instance"], sample["sequence"])
        if key not in publications or publications[key] != sample["value"]:
            issues.append({"rule": "payload_identity", "detail": "Consumer bytes differ from publisher ledger"})
        fresh = (sample["source_instance"] == boundary["source_instance"]
                 and sample["sequence"] > boundary["sequence"])
        if not fresh:
            issues.append({"rule": "freshness", "detail": "Historical or wrong-source sample accepted as fresh",
                           "sequence": sample["sequence"], "watermark": boundary["sequence"]})
        fresh_delivered |= fresh
    if not fresh_delivered:
        issues.append({"rule": "fresh_progress", "detail": "No post-boundary sample reached the consumer"})
    return issues

