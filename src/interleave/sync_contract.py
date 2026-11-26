"""Reconstruct mutex ownership from the stored native transcript.

This checker does not accept the coordinator's cycle/choice booleans as proof.
Kernel snapshots are retained execution evidence, not a second live execution.
The supported ABI is QNX 8 x86_64; errno values are target values, not host errno.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path

POLICY = "continue_enabled_else_lowest_v1"
OPERATIONS = {"lock", "try", "unlock", "init", "destroy"}


def fingerprint():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def same(a, b):
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


class Transcript:
    def __init__(self, trial, bound, constraints=None):
        self.trial, self.bound, self.constraints = trial, bound, constraints
        self.count = trial["workers"]
        need(type(self.count) is int and 1 <= self.count <= 8, "Invalid worker count")
        self.failure_exits = trial["identity"]["failure_exits"]
        need(isinstance(self.failure_exits, list) and len(self.failure_exits) <= 16 and
             all(type(code) is int and 1 <= code <= 125 for code in self.failure_exits) and
             self.failure_exits == sorted(set(self.failure_exits)), "Invalid declared test exits")
        self.actors = [dict(tid=None, sequence=0, occurrence=0, cpp_calls=0, pending=None, done=False) for _ in range(self.count)]
        self.objects, self.next_resource = {}, 0
        self.grants, self.previous, self.preemptions = [], None, 0
        self.executing = None
        self.diagnostic, self.diagnostic_releases, self.diagnostic_acks = None, [], []
        self.hello = False
        self.main_ready = None
        self.main_released = False
        self.acquisitions = 0

    def settle(self):
        need(self.main_ready and all(a["tid"] and (a["done"] or a["pending"]) for a in self.actors), "Grant before quiescent workers")
        for a in self.actors:
            f = a["pending"]
            if not f:
                continue
            m = self.objects.get(f["address"])
            if m is None or not m["live"]:
                need(f["operation"] == "init" or f["initial_owner"] in {0, 0xffffffff}, "Unobserved initial owner")
                self.objects[f["address"]] = self.new_object(f["mutex_kind"])
            elif f["operation"] != "init":
                need(m["type"] == f["mutex_kind"], "Unannounced mutex type change")

    def new_object(self, kind):
        m = dict(resource=self.next_resource, type=kind, owner=None, depth=0, acquired=0, live=True)
        self.next_resource += 1
        return m

    def enabled(self):
        result = []
        for i, a in enumerate(self.actors):
            if f := a["pending"]:
                m = self.objects[f["address"]]
                if f["operation"] != "lock" or m["owner"] is None or (m["owner"] == i and m["type"] == 0):
                    result.append(i)
        return result

    def cycle(self):
        for start in range(self.count):
            chain, actor = [], start
            while actor is not None and self.actors[actor]["pending"]:
                if actor in chain:
                    cycle = chain[chain.index(actor):]
                    index = cycle.index(min(cycle))
                    return cycle[index:] + cycle[:index]
                chain.append(actor)
                f = self.actors[actor]["pending"]
                if f["operation"] != "lock":
                    break
                m = self.objects[f["address"]]
                if m["owner"] == actor and m["type"] == 0:
                    break
                actor = m["owner"]
        return []

    def consume(self, f):
        fields = {"kind", "actor", "tid", "sequence", "occurrence", "operation", "address", "mutex_kind", "initial_owner", "result", "origin", "cpp_calls"}
        need(isinstance(f, dict) and set(f) == fields, "Invalid transcript fields")
        need(all(type(f[k]) is int for k in fields - {"kind", "operation"}), "Noninteger native event field")
        need(all(0 <= f[k] < 2**64 for k in ["tid", "sequence", "occurrence", "address", "cpp_calls"]) and f["origin"] in {0,1} and
             all(0 <= f[k] < 2**32 for k in ["actor", "mutex_kind", "initial_owner"]) and -2**31 <= f["result"] < 2**31,
             "Native event exceeds wire field width")
        kind, actor = f["kind"], f["actor"]
        need(kind in {"hello", "main_ready", "main_release", "start", "request", "grant", "ack", "done", "diagnostic_release", "diagnostic_ack"}, "Unknown transcript event")
        if kind == "hello":
            need(not self.hello and actor == 0xffffffff and f["tid"] == 1 and f["sequence"] == 0 and not f["origin"] and not f["cpp_calls"], "Invalid hello")
            self.hello = True
            return
        if kind in {"main_ready", "main_release"}:
            need(self.hello and actor==0xffffffff and f["tid"]==1 and f["sequence"]==1 and f["occurrence"]==0 and not f["origin"] and not f["cpp_calls"], "Invalid main boundary")
            if kind=="main_ready":
                need(self.main_ready is None, "Repeated main boundary")
                self.main_ready=f
            else:
                need(self.main_ready and not self.main_released and all(a["done"] for a in self.actors) and
                     same(f,dict(self.main_ready,kind="main_release")), "Main released before workers completed")
                self.main_released=True
            return
        need(self.hello and type(actor) is int and 0 <= actor < self.count, "Invalid actor")
        a = self.actors[actor]
        if kind not in {"grant", "diagnostic_release"}:
            need(f["sequence"] == a["sequence"], "Actor sequence mismatch")
            a["sequence"] += 1
        if kind == "start":
            need(a["tid"] is None and f["occurrence"] == 0 and f["tid"] not in [x["tid"] for x in self.actors], "Reused actor incarnation")
            need(type(f["tid"]) is int and 1 < f["tid"] < 4096, "Unsupported TID")
            need(not f["origin"] and not f["cpp_calls"], "Invalid initial C++ coverage")
            a["tid"] = f["tid"]
            return
        need(a["tid"] == f["tid"] and not a["done"], "Inactive actor")
        need(f["cpp_calls"]==a["cpp_calls"]+(f["origin"] if kind=="request" else 0), "C++ API coverage mismatch")
        if kind == "done":
            need(not a["pending"] and self.executing is None and f["occurrence"] == a["occurrence"] and not f["origin"], "Invalid completion")
            need(all(m["owner"] != actor for m in self.objects.values()), "Actor completed owning a mutex")
            a["done"] = True
            return
        need(f["operation"] in OPERATIONS and type(f["address"]) is int and f["address"] > 0, "Invalid mutex operation")
        if kind == "request":
            need(not a["pending"] and self.executing is None and f["occurrence"] == a["occurrence"] + 1, "Invalid request")
            need(type(f["mutex_kind"]) is int and f["mutex_kind"] in {0, 1, 2}, "Unsupported mutex kind")
            need(not f["origin"] or f["operation"] in {"lock","try","unlock"}, "Invalid C++ operation")
            a["cpp_calls"]=f["cpp_calls"]
            a["occurrence"] += 1
            a["pending"] = f
            return
        request = a["pending"]
        if kind == "ack":
            need(self.executing is not None and self.executing[0] == actor, "Ack without grant")
            request = self.executing[1]
        need(request is not None and all(request[k] == f[k] for k in ["address", "operation", "occurrence", "origin"]), "Request identity mismatch")
        if kind in {"grant", "diagnostic_release"}:
            need(same(f, dict(request, kind=kind)), "Grant identity changed")
            self.settle()
            if kind == "diagnostic_release":
                found = self.cycle()
                need(found and actor in found and actor not in self.diagnostic_releases, "Invalid diagnostic release")
                need(self.diagnostic is None or self.diagnostic == found, "Diagnostic cycle changed")
                self.diagnostic = found
                self.diagnostic_releases.append(actor)
                return
            need(self.diagnostic is None and not self.cycle() and self.executing is None, "Grant after a cycle")
            enabled = self.enabled()
            was_enabled = self.previous in enabled
            choices = [i for i in enabled if self.preemptions + int(was_enabled and i != self.previous) <= self.bound]
            need(actor in choices, "Grant exceeds the switch bound or is blocked")
            if self.constraints is not None:
                wanted = self.constraints.get(len(self.grants), self.previous if was_enabled else choices[0])
                need(actor == wanted, "Completion policy or constraint mismatch")
            self.preemptions += int(was_enabled and actor != self.previous)
            self.previous = actor
            self.grants.append(dict(actor=actor, choices=choices, enabled=enabled, preemptions=self.preemptions,
                                    occurrence=f["occurrence"], operation=f["operation"], resource=self.objects[f["address"]]["resource"], origin=f["origin"]))
            self.executing = actor, request
            a["pending"] = None
            return
        m = self.objects[request["address"]]
        if kind == "diagnostic_ack":
            need(self.diagnostic == [actor] and actor in self.diagnostic_releases and f["result"] == 45
                 and m["owner"] == actor and m["type"] != 0, "Native error does not confirm the declared cycle")
            self.diagnostic_acks.append(actor)
            return
        expected = 16 if request["operation"] == "try" and m["owner"] is not None and not (m["owner"] == actor and m["type"] == 0) else 0
        need(f["result"] == expected, "Actual native result contradicts ownership")
        if expected == 0:
            op = request["operation"]
            if op in {"lock", "try"}:
                need(m["owner"] is None or (m["owner"] == actor and m["type"] == 0), "Acquired owned mutex")
                m["owner"] = actor
                m["depth"] += 1
                self.acquisitions += 1
                if m["depth"] == 1:
                    m["acquired"] = request["occurrence"]
            elif op == "unlock":
                need(m["owner"] == actor and m["depth"] > 0, "Unlock lacks observed ownership")
                m["depth"] -= 1
                if not m["depth"]:
                    m["owner"], m["acquired"] = None, 0
            else:
                need(m["owner"] is None, "Lifecycle while owned")
                if op == "init":
                    self.objects[request["address"]] = self.new_object(request["mutex_kind"])
                else:
                    m["live"] = False
        self.executing = None

    def finish(self):
        need(self.acquisitions > 0 and type(self.trial.get("observed_acquisitions")) is int and self.trial["observed_acquisitions"] == self.acquisitions,
             "No verified mutex acquisition coverage")
        need(same(self.grants, self.trial["decisions"]), "Coordinator decisions differ from reconstructed choices")
        if self.constraints:
            need(max(self.constraints) < len(self.grants), "Unused replay constraints")
        if not self.diagnostic:
            code=self.trial.get("application_exit")
            need(all(a["done"] for a in self.actors) and self.main_released and self.executing is None and type(code) is int and
                 (code==0 or code in self.failure_exits),
                 "Clean trial lacks full worker/process completion")
            need(not self.trial.get("cycle") and not self.trial["confirmations"], "Unexpected failure claim")
            if code:
                need(self.trial["classification"]=="declared-test-exit", "Missing declared test outcome")
                return [dict(rule="test-exit:"+str(code),detail="Declared application test failure",exit_code=code)]
            need(not self.trial["classification"], "Unexpected failure classification")
            return []
        need(not self.main_released, "Main was released during a diagnosed worker cycle")
        need(set(self.diagnostic_releases) == set(self.diagnostic), "Incomplete diagnostic releases")
        description = []
        for actor in self.diagnostic:
            f = self.actors[actor]["pending"]
            m = self.objects[f["address"]]
            description.append(dict(actor=actor, occurrence=f["occurrence"], owner=m["owner"], owner_acquisition=m["acquired"],
                                    resource=m["resource"], address=f["address"], mutex_kind=m["type"]))
        need(same(self.trial["cycle"], description), "Coordinator cycle differs from observed ownership")
        confirmations = self.trial["confirmations"]
        if self.trial["classification"] == "native-rejected-nonrecursive-reentry":
            need(len(description) == 1 and self.diagnostic_acks == self.diagnostic and
                 same(confirmations, [dict(actor=self.diagnostic[0], native_error=45, is_EDEADLK=True)]), "Missing native EDEADLK confirmation")
        else:
            need(self.trial["classification"] == "kernel-mutex-wait-cycle" and len(confirmations) == len(description), "Missing kernel confirmation")
            for edge, proof in zip(description, confirmations):
                need(all(type(proof[k]) is int for k in ["actor", "tid", "returned_tid", "devctl_error", "expected_object", "kernel_object"]), "Invalid kernel evidence field type")
                need(proof["actor"] == edge["actor"] and proof["tid"] == self.actors[edge["actor"]]["tid"] == proof["returned_tid"] and
                     proof["devctl_error"] == 0 and proof["pid_matches"] is True and proof["mutex_state"] is True and proof["matched"] is True and
                     proof["kernel_object"] == proof["expected_object"] == edge["address"] + 4, "Kernel wait identity mismatch")
        # ASLR addresses and global first-seen resource numbers are deliberately
        # excluded. Retain operation/owner-acquisition ordinals and cycle relation.
        semantic = [{k: edge[k] for k in ["actor", "occurrence", "owner", "owner_acquisition", "mutex_kind"]} for edge in description]
        signature = hashlib.sha256(json.dumps(semantic, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return [dict(rule="mutex-cycle:" + signature, detail=self.trial["classification"], cycle=semantic)]


def check(trial, bound=None, constraints=None):
    if trial.get("status") != "complete":
        return []
    need(type(trial.get("schema_version")) is int and trial["schema_version"] == 1 and trial.get("scenario") == "mutex" and trial.get("platform") == "qnx" and
         trial.get("completion_policy") == POLICY and trial.get("mutex_owner_offset") == 4 and
         trial.get("startup_policy")=="workers_after_main_join_v1" and
         trial.get("interception_scope")=="executable_cpp_api_and_observed_mutex_v1", "Unsupported native adapter identity")
    bound = trial["bound"] if bound is None else bound
    need(type(bound) is int and 0 <= bound <= 2 and isinstance(trial["events"], list), "Invalid bound or event stream")
    model = Transcript(trial, bound, constraints)
    for event in trial["events"]:
        model.consume(event)
    return model.finish()
