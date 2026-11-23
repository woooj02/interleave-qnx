#!/usr/bin/env python3
"""Corroborate native replay process lifetimes and grant order in traceprinter output."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

HEADER = re.compile(r"^t:(0x[0-9a-fA-F]+) CPU:([0-9]+) (\w+)\s*:(\S+)")
FIELD = re.compile(r"(?<![A-Za-z_>])([A-Za-z_][\w>_-]*):(0x[0-9a-fA-F]+|[0-9]+)")
LOW32 = (1 << 32) - 1


def events(path):
    block, first = [], 0
    with path.open() as stream:
        for number, line in enumerate(stream, 1):
            if line.startswith("t:"):
                if block:
                    yield first, "".join(block)
                block, first = [line], number
            elif block:
                block.append(line)
        if block:
            yield first, "".join(block)


def inspect_trace(path):
    running, pending, replying, lifetimes, grants, kills = {}, {}, {}, {}, [], []
    for number, block in events(path):
        header = HEADER.match(block)
        if not header:
            continue
        stamp, cpu, kind, event = header.groups()
        fields = {m[1]: int(m[2], 16 if m[2].startswith("0x") else 10) for m in FIELD.finditer(block)}
        if kind == "THREAD" and event == "THRUNNING":
            running[cpu] = fields["pid"]
        owner = running.get(cpu)
        identity = {"line": number, "cycles": int(stamp, 16)}
        if kind == "PROCESS" and event in ("PROCCREATE", "PROCDESTROY"):
            lifetimes.setdefault(fields["pid"], {})[event] = {**identity, "parent": fields.get("ppid")}
        if kind == "KER_CALL" and event == "SIGNAL_KILL/26":
            kills.append({**identity, **fields, "caller": owner})
        if kind == "KER_EXIT" and event == "MSG_RECEIVEV/14":
            words = re.search(r'rmsg\[0\]:.*?\(0x00000001 0x00000001 (0x[0-9a-fA-F]+)\)', block)
            sender = re.search(r"info->pid:([0-9]+)", block)
            if words and sender and "rcvid" in fields:
                pending[owner, fields["rcvid"]] = (int(sender[1]), int(words[1], 16), number)
        if kind == "KER_CALL" and event == "MSG_REPLYV/15":
            words = re.search(r'smsg\[0\]:.*?\(0x00000001 0x00000004 (0x[0-9a-fA-F]+)\)', block)
            if words and "rcvid" in fields:
                request = pending.pop((owner, fields["rcvid"]), None)
                if request and request[1] == int(words[1], 16):
                    replying[owner] = {**identity, "coordinator_pid": owner, "receive_handle": fields["rcvid"],
                                       "sender_pid": request[0], "actor": request[1], "receive_line": request[2]}
        if kind == "KER_EXIT" and event == "MSG_REPLYV/15":
            reply = replying.pop(owner, None)
            if reply and fields.get("ret_val") == 0:
                grants.append({**reply, "reply_exit_line": number})
    return lifetimes, grants, kills


def correlate(replay, decoded):
    if replay.get("platform") != "qnx" or not replay.get("trials"):
        raise ValueError("Correlation requires retained native replay attempts")
    lifetimes, grants, kills = inspect_trace(decoded)
    attempts, used = [], set()
    for attempt in replay["trials"]:
        trial = attempt["trial"]
        if trial.get("platform") != "qnx" or trial.get("control_transport") != "qnx-msgsend":
            raise ValueError("Replay contains a non-QNX trial")
        processes = trial["processes"]
        faults = trial["fault_decisions"]
        pids = set(processes.values()) | {f["replacement_pid"] for f in faults}
        if used & pids:
            raise ValueError("Process identities overlap across trials; trace linkage is ambiguous")
        used.update(pids)
        life_ok = all(pid in lifetimes and all(event in lifetimes[pid] for event in ("PROCCREATE", "PROCDESTROY"))
                      for pid in pids)
        parents = {lifetimes[pid]["PROCCREATE"]["parent"] for pid in pids
                   if pid in lifetimes and "PROCCREATE" in lifetimes[pid]}
        coordinator = next(iter(parents)) if len(parents) == 1 else None
        life_ok = (life_ok and coordinator is not None and all(
            lifetimes[pid]["PROCDESTROY"]["parent"] == coordinator
            and lifetimes[pid]["PROCCREATE"]["cycles"] < lifetimes[pid]["PROCDESTROY"]["cycles"] for pid in pids))
        observed = [g for g in grants if g["sender_pid"] in pids and g["actor"] != 3]
        expected = []
        for decision in trial["decisions"]:
            actor = decision["actor"]
            if trial["scenario"] == "registry":
                pid = processes["registry"]
            elif actor == 2:
                pid = processes["publisher"]
            elif decision["incarnation"] == 1:
                pid = processes["initial_gateway"]
            else:
                replacements = [f["replacement_pid"] for f in faults
                                if f["replacement_incarnation"] == decision["incarnation"]]
                if len(replacements) != 1:
                    raise ValueError("A grant has no unique process incarnation")
                pid = replacements[0]
            expected.append((actor, pid, decision["receive_handle"]))
        order_ok = len(observed) == len(expected)
        if order_ok:
            for actual, (actor, pid, handle) in zip(observed, expected):
                displayed = actual["receive_handle"]
                matched = displayed == (handle if displayed > LOW32 else handle & LOW32)
                life = lifetimes.get(pid, {})
                order_ok &= (actual["actor"] == actor and actual["sender_pid"] == pid and matched
                             and actual["coordinator_pid"] == coordinator
                             and "PROCCREATE" in life and "PROCDESTROY" in life
                             and life["PROCCREATE"]["cycles"] <= actual["cycles"] <= life["PROCDESTROY"]["cycles"])
        restarts = []
        for fault in faults:
            old, new = fault["terminated_pid"], fault["replacement_pid"]
            destroy = lifetimes.get(old, {}).get("PROCDESTROY")
            create = lifetimes.get(new, {}).get("PROCCREATE")
            signals = [k for k in kills if k.get("pid") == old and k.get("signo") == fault["signal"]
                       and k["caller"] == coordinator and destroy and k["cycles"] <= destroy["cycles"]]
            restarts.append({"terminated_pid": old, "replacement_pid": new,
                             "signal_lines": [k["line"] for k in signals],
                             "destroy_line": destroy["line"] if destroy else None,
                             "create_line": create["line"] if create else None,
                             "matched": bool(signals and create and destroy and destroy["cycles"] < create["cycles"])})
        attempts.append({"attempt": attempt["attempt"], "trial_id": trial["trial_id"],
                         "coordinator_pid": coordinator, "process_lifetimes_matched": bool(life_ok),
                         "expected_grants": len(expected), "observed_grants": len(observed),
                         "grant_order_matched": bool(order_ok), "grants": observed, "restarts": restarts,
                         "corroborated": bool(life_ok and order_ok and all(r["matched"] for r in restarts))})
    return {"schema_version": 1, "platform": "qnx", "corroborated": all(a["corroborated"] for a in attempts),
            "scope": "Process lifetimes, restart signal/order, and IPC arrival/grant order linked by recorded PID/incarnation",
            "receive_id_limit": "The installed decoder displays 32-bit receive IDs. Matching uses those low bits with coordinator/sender PID, actor and process lifetime; upper bits are not corroborated.",
            "trial_id_limit": "Trial IDs are linked through replay process records; they are not decoded from kernel payloads.",
            "coverage_limit": "This corroborates observed executions, not exhaustive schedules or unchanged timing.",
            "attempts": attempts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("--decoded", type=Path, required=True)
    parser.add_argument("--kernel-trace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    replay = json.loads(args.replay.read_text())
    trace_hash = hashlib.sha256(args.kernel_trace.read_bytes()).hexdigest()
    if trace_hash != replay.get("kernel_trace", {}).get("sha256"):
        raise ValueError("The captured kernel trace differs from the replay receipt")
    result = correlate(replay, args.decoded)
    result["files"] = {"replay_sha256": hashlib.sha256(args.replay.read_bytes()).hexdigest(),
                       "kernel_sha256": trace_hash, "decoded_sha256": hashlib.sha256(args.decoded.read_bytes()).hexdigest()}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"platform": "qnx", "corroborated": result["corroborated"], "attempts": len(result["attempts"]),
                      "receive_id_upper_bits_verified": False}))
    return 0 if result["corroborated"] else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError) as error:
        print("Trace correlation incomplete: " + str(error), file=sys.stderr)
        raise SystemExit(2)
