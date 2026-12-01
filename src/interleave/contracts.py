"""Check observed behavior against publisher or independent kernel observations."""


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


def _signed(value, label, low=-1, high=(1 << 31) - 1):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(label + " must be a bounded signed integer")
    return value


def _kernel_connection(value):
    record = _object(value, "Kernel connection")
    for field in ("owner_pid", "requested_coid", "server_pid", "server_channel", "flags", "dead_flag"):
        _uint(record.get(field), "Kernel " + field, 1 if field in {"owner_pid", "dead_flag"} else 0)
    _signed(record.get("returned_coid"), "Kernel lookup result")
    return record


def _live_endpoint(value, generation):
    record = _object(value, "Independent endpoint probe")
    for field in ("pid", "channel", "generation", "observer_reply"):
        _uint(record.get(field), "Endpoint " + field, 1 if field == "pid" else 0)
    if (type(record.get("alive")) is not bool or not record["alive"]
            or record["generation"] != generation or record["observer_reply"] != generation):
        raise ValueError("Independent probe does not establish the expected live endpoint")
    return record


def _connected(connection, endpoint):
    # ConnectServerInfo may return the next higher coid. A positive result is
    # insufficient, even if the connection happens to have the same server.
    return (connection["returned_coid"] == connection["requested_coid"]
            and connection["server_pid"] == endpoint["pid"]
            and connection["server_channel"] == endpoint["channel"]
            and not connection["flags"] & connection["dead_flag"])


_OUTCOMES = {"read_first", "ready_on_arm", "pulse", "lost"}


def _notify_violations(trial, data):
    """A reader that armed for input must be told about input that is already waiting or arrives later."""
    target = _object(trial.get("target"), "QNX target identity")
    if (trial.get("platform") != "qnx" or trial.get("control_transport") != "qnx-msgsend"
            or target.get("system") != "QNX" or type(target.get("release")) is not str
            or not target["release"].startswith("8.")):
        raise ValueError("Resource-manager notification evidence requires actual QNX 8 identity")
    if trial.get("restarts") != 0 or trial.get("fault_decisions") != []:
        raise ValueError("The notification profile has no fault injection")
    published = _object(data.get("publication"), "Publisher record")
    manager = _object(data.get("resource_manager"), "Resource manager record")
    reader = _object(data.get("reader"), "Reader record")
    sequence = _uint(published.get("sequence"), "Published sequence", 1)
    if type(published.get("value")) is not int:
        raise ValueError("Published value must be an integer")
    counts = {name: _uint(manager.get(name), "Resource manager " + name) for name in
              ("writes", "empty_reads", "arm_requests", "writes_before_arm", "pulses_triggered")}
    flags = [manager.get("arm_reported_input"), manager.get("unread_at_end"), reader.get("pulse_received")]
    if any(type(flag) is not bool for flag in flags):
        raise ValueError("Notification flags must be boolean")
    outcome = reader.get("outcome")
    if outcome not in _OUTCOMES:
        raise ValueError("Reader outcome is not a recorded notification outcome")
    if counts["writes"] != 1 or counts["pulses_triggered"] > 1 or counts["arm_requests"] > 1:
        raise ValueError("Resource manager counts differ from the single-write workload")
    if reader["pulse_received"] != (outcome == "pulse") or (outcome == "pulse") != bool(counts["pulses_triggered"]):
        raise ValueError("Pulse evidence differs between the manager and the reader")
    if (outcome == "read_first") != (counts["arm_requests"] == 0):
        raise ValueError("Arm evidence differs from the reader outcome")
    if outcome == "ready_on_arm" and not manager["arm_reported_input"]:
        raise ValueError("Reader saw ready input that the manager did not report")
    for name, value in (("sequence", reader.get("sequence")), ("value", reader.get("value"))):
        if type(value) is not int:
            raise ValueError("Reader " + name + " must be an integer")
    if outcome == "lost":
        if manager["arm_reported_input"] or not manager["unread_at_end"]:
            raise ValueError("Lost-notification evidence is inconsistent with the manager record")
        detail = ("The reader armed for input after the reading was stored; the resource manager reported "
                  "nothing ready and sent no pulse" if counts["writes_before_arm"] else
                  "The reading arrived after the reader armed for input, but the resource manager sent no pulse")
        return [{"rule": "notified_delivery", "detail": detail + ", so the reader would wait indefinitely",
                 "writes_before_arm": counts["writes_before_arm"], "pulses_triggered": 0}]
    if (reader["sequence"], reader["value"]) != (sequence, published["value"]):
        return [{"rule": "payload_identity", "detail": "Reader bytes differ from the published reading"}]
    return []


def _coid_violations(trial, data):
    target = _object(trial.get("target"), "QNX target identity")
    if (trial.get("platform") != "qnx" or trial.get("control_transport") != "qnx-msgsend"
            or target.get("system") != "QNX" or type(target.get("release")) is not str
            or not target["release"].startswith("8.")):
        raise ValueError("Connection lifecycle evidence requires actual QNX 8 identity")
    restarts = _uint(trial.get("restarts"), "Connection restart count")
    if restarts not in {0, 1}:
        raise ValueError("Unsupported connection restart count")
    before, after = (_kernel_connection(data.get(name)) for name in ("connection_before", "connection_after"))
    original = _live_endpoint(data.get("endpoint_before"), 1)
    endpoint = _live_endpoint(data.get("endpoint_after"), restarts + 1)
    processes = _object(trial.get("processes"), "Observed processes")
    owner = _uint(processes.get("connection_manager"), "Connection manager PID", 1)
    initial = _uint(processes.get("initial_endpoint"), "Initial endpoint PID", 1)
    if (before["owner_pid"] != owner or after["owner_pid"] != owner or original["pid"] != initial
            or data.get("owner_alive") is not True or not _connected(before, original)):
        raise ValueError("Initial connection or surviving owner lacks independent kernel evidence")
    if type(data.get("reconnection_completed")) is not bool or data["reconnection_completed"] != bool(restarts):
        raise ValueError("Reconnection completion differs from the executed fault")
    faults = _records(trial.get("fault_decisions"), "Connection faults")
    if len(faults) != restarts:
        raise ValueError("Connection fault evidence differs from execution")
    decisions = _records(trial.get("decisions"), "Connection checkpoints")
    for decision in decisions:
        if _uint(decision.get("actor"), "Connection actor") > 1:
            raise ValueError("Unsupported connection actor")
    points = [(d.get("actor"), d.get("checkpoint")) for d in decisions]
    required = [(0, "notification.arm"), (1, "reconnector.before_replace")]
    if restarts:
        required += [(0, "notification.before_receive"), (0, "notification.before_cleanup")]
    if (len(points) != len(required) or any(points.count(point) != 1 for point in required)
            or points[0] != required[0]):
        raise ValueError("Connection checkpoint sequence is incomplete or ambiguous")
    notification = data.get("notification")
    if restarts:
        replacement = _uint(processes.get("replacement_endpoint"), "Replacement endpoint PID", 1)
        fault = faults[0]
        for field in ("terminated_pid", "replacement_pid", "placement_grant", "signal"):
            _uint(fault.get(field), "Connection fault " + field)
        if (replacement == initial or endpoint["pid"] != replacement or fault["terminated_pid"] != initial
                or fault["replacement_pid"] != replacement or fault.get("action") != "restart"
                or fault["signal"] != 9 or fault["placement_grant"] not in {0, 1}):
            raise ValueError("Connection fault does not identify the old and replacement endpoints")
        notification = _object(notification, "Kernel death notification")
        if (_signed(notification.get("code"), "Death pulse code", -128, 127) != -35
                or _uint(notification.get("coid"), "Death pulse coid") != before["requested_coid"]):
            raise ValueError("Death notification does not match the original connection")
        received = points.index((0, "notification.before_receive"))
        cleanup = points.index((0, "notification.before_cleanup"))
        reconnected = points.index((1, "reconnector.before_replace")) < cleanup
        if received >= cleanup or type(notification.get("after_reconnect")) is not bool or notification["after_reconnect"] != reconnected:
            raise ValueError("Death cleanup order conflicts with recorded checkpoints")
        query = _signed(notification.get("query_return"), "Death-handler kernel lookup")
        if reconnected:
            if before["requested_coid"] != after["requested_coid"]:
                raise ValueError("The late-notification trial did not exercise numeric ID reuse")
            if query != before["requested_coid"]:
                raise ValueError("Late cleanup lacks the expected live connection before handling")
        elif query == before["requested_coid"]:
            raise ValueError("Early cleanup claims a live original server after its termination")
        attempted = notification.get("detach_attempted")
        error = _uint(notification.get("detach_errno"), "Detach errno")
        if type(attempted) is not bool:
            raise ValueError("Detach action must identify whether it ran")
        if attempted:
            result = _signed(notification.get("detach_return"), "Detach result", -1, 0)
            if (result == 0) != (error == 0):
                raise ValueError("Detach result and errno disagree")
        elif notification.get("detach_return") is not None or error:
            raise ValueError("An unattempted detach has an execution result")
    elif (notification is not None or endpoint["pid"] != initial
          or before["requested_coid"] != after["requested_coid"]):
        raise ValueError("No-restart control contains an unexplained lifecycle transition")
    if not _connected(after, endpoint):
        return [{"rule": "live_connection", "detail": "Live endpoint no longer matches the manager's exact kernel connection",
                 "requested_coid": after["requested_coid"], "returned_coid": after["returned_coid"],
                 "endpoint_pid": endpoint["pid"]}]
    return []


def violations(trial: dict) -> list[dict]:
    _object(trial, "Trial")
    if not isinstance(trial.get("status"), str) or not trial["status"]:
        raise ValueError("Trial status must identify its execution outcome")
    if trial["status"] != "complete":
        return []  # A partial execution is not evidence of a clean result.
    if trial.get("scenario") not in {"gateway", "registry", "coid", "notify"}:
        raise ValueError("Unsupported contract scenario")
    data = _object(trial.get("observations"), "Contract observations")
    if trial["scenario"] == "coid":
        return _coid_violations(trial, data)
    if trial["scenario"] == "notify":
        return _notify_violations(trial, data)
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

