"""Optional QNX synchronization adapter for separately built pthread clients."""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import time

from .engine import evaluate, reduce_failure
from .process_backend import Service, ssh_command
from .sync_contract import POLICY, check


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class SyncCampaign:
    program: str
    workers: int
    arguments: tuple[str, ...] = ()
    variant: str = "faulty"
    max_preemptions: int = 2
    max_grants: int = 512
    max_trials: int = 500
    max_seconds: float = 300
    trial_timeout: float = 10
    scenario: str = "mutex"
    contract: str = "worker-mutex-and-test-outcome"
    max_restarts: int = 0
    restart_placements: None = None
    failure_exits: tuple[int, ...] = ()

    def __post_init__(self):
        if not isinstance(self.program, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", self.program):
            raise ValueError("Application must be an executable basename")
        if self.scenario != "mutex" or self.contract != "worker-mutex-and-test-outcome" or self.variant not in {"faulty", "fixed"}:
            raise ValueError("Unsupported synchronization campaign")
        if type(self.max_restarts) is not int or self.max_restarts != 0 or self.restart_placements is not None:
            raise ValueError("This optional adapter does not inject process restarts")
        for value, low, high in [(self.workers, 1, 8), (self.max_preemptions, 0, 2), (self.max_grants, 1, 1000), (self.max_trials, 1, 10000)]:
            if type(value) is not int or not low <= value <= high:
                raise ValueError("Invalid synchronization campaign limit")
        if any(type(value) not in {int, float} or not 0 < value <= 86400 for value in [self.max_seconds, self.trial_timeout]) or self.trial_timeout > 60:
            raise ValueError("Invalid campaign or trial time limit")
        if not isinstance(self.arguments, (list, tuple)) or len(self.arguments) > 16 or any(not isinstance(s, str) or len(s.encode()) > 1024 or "\0" in s for s in self.arguments):
            raise ValueError("Invalid application arguments")
        object.__setattr__(self, "arguments", tuple(self.arguments))
        if not isinstance(self.failure_exits, (list, tuple)) or len(self.failure_exits)>16 or any(type(v) is not int or not 1<=v<=125 for v in self.failure_exits) or len(set(self.failure_exits))!=len(self.failure_exits):
            raise ValueError("Declared test failures must be distinct exit codes from 1 through 125")
        object.__setattr__(self, "failure_exits", tuple(sorted(self.failure_exits)))

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or value.get("schema_version") != 2 or type(value.get("schema_version")) is not int or set(value) - {"schema_version", "application", "variant", "bounds", "expectation"}:
            raise ValueError("Expected a schema_version 2 synchronization campaign")
        app, bounds = value.get("application"), value.get("bounds", {})
        if not isinstance(app, dict) or set(app) - {"program", "workers", "arguments"} or not isinstance(bounds, dict) or set(bounds) - {"max_preemptions", "max_grants", "max_trials", "max_seconds", "trial_timeout"}:
            raise ValueError("Unknown or malformed synchronization configuration")
        expectation = value.get("expectation", {})
        if not isinstance(expectation, dict) or set(expectation)-{"failure_exits"}:
            raise ValueError("Unknown test-outcome expectation")
        return cls(**app, variant=value.get("variant", "faulty"), **expectation, **bounds)


class SyncBackend:
    platform, completion_policy = "qnx", POLICY
    supports_fault_search = False

    def __init__(self, build_dir: Path, target: str, remote_dir: str):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", target or ""):
            raise ValueError("A configured SSH host alias is required")
        if not remote_dir or not remote_dir.startswith("/") or any(c in remote_dir for c in "\0\r\n"):
            raise ValueError("An absolute private target directory is required")
        self.build_dir, self.target, self.remote_dir = Path(build_dir), target, remote_dir.rstrip("/")
        self.service, self.metadata = None, {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.service:
            self.service.close()
        self.service, self.metadata = None, {}

    def configuration(self, campaign):
        return dict(program=self.remote_dir + "/" + campaign.program, preload=self.remote_dir + "/libinterleave-mutex.so",
                    workers=campaign.workers, arguments=list(campaign.arguments), failure_exits=list(campaign.failure_exits))

    def describe(self, campaign):
        if not self.service:
            self.service = Service(ssh_command(self.target) + [shlex.quote(self.remote_dir + "/interleave-mutex-runner") + " --serve"])
        key = (campaign.program, campaign.workers, campaign.arguments, campaign.failure_exits)
        expected = dict(application=hashlib.sha256((self.build_dir / campaign.program).read_bytes()).hexdigest(),
                        preload=hashlib.sha256((self.build_dir / "libinterleave-mutex.so").read_bytes()).hexdigest(),
                        coordinator=hashlib.sha256((self.build_dir / "interleave-mutex-runner").read_bytes()).hexdigest(),
                        arguments=list(campaign.arguments), workers=campaign.workers, failure_exits=list(campaign.failure_exits))
        if key not in self.metadata:
            meta = self.service.request("describe", timeout=120, configuration=self.configuration(campaign))["metadata"]
            if (meta.get("system") != "QNX" or not meta.get("release", "").startswith("8.") or
                    meta.get("platform") != "qnx" or meta.get("control_transport") != "qnx-msgsend" or
                    meta.get("receive_handle_bytes") != 8 or meta.get("mutex_owner_offset") != 4 or
                    meta.get("control_version") != 5 or meta.get("startup_policy") != "workers_after_main_join_v1" or
                    meta.get("interception_scope") != "executable_cpp_api_and_observed_mutex_v1"):
                raise ValueError("Target is not the supported QNX 8 x86_64 adapter ABI")
            identity = meta["identity"]
            if identity != expected:
                raise ValueError("Native application/preload/coordinator differs from the local release")
            self.metadata[key] = meta
        if self.metadata[key]["identity"] != expected:
            raise ValueError("Local release changed during the campaign")
        return self.metadata[key]

    def fingerprint(self, campaign):
        return digest(dict(program=campaign.program, identity=self.describe(campaign)["identity"]))

    def run(self, campaign, bound, constraints):
        if type(bound) is not int or not 0 <= bound <= campaign.max_preemptions or not isinstance(constraints, dict) or any(
                type(i) is not int or not 0 <= i < campaign.max_grants or type(a) is not int or not 0 <= a < campaign.workers
                for i, a in constraints.items()):
            raise ValueError("Invalid bound or schedule constraint")
        meta = self.describe(campaign)
        start = time.monotonic()
        trial = self.service.request("trial", timeout=campaign.trial_timeout + 10,
            configuration=self.configuration(campaign), identity=meta["identity"], bound=bound,
            max_grants=campaign.max_grants, timeout_ms=max(100, int(campaign.trial_timeout * 1000)),
            nonce=secrets.randbits(63) + 1, constraints={str(k): v for k, v in constraints.items()})["trial"]
        if (trial.get("identity") != meta["identity"] or type(trial.get("workers")) is not int or trial["workers"] != campaign.workers or
                trial.get("scenario") != "mutex" or trial.get("platform") != "qnx" or trial.get("completion_policy") != POLICY):
            raise ValueError("Synchronization trial identity mismatch")
        trial.update(variant=campaign.variant, application_name=campaign.program, bound=bound,
                     runner_sha256=digest(dict(program=campaign.program, identity=meta["identity"])), duration_seconds=time.monotonic() - start,
                     control_transport="qnx-msgsend", target={k: meta[k] for k in ["system", "release", "machine"]})
        return trial


def oracle(trial):
    try:
        return evaluate(trial, validator=check)
    except (KeyError, TypeError, IndexError) as error:
        trial["execution_status"], trial["status"], trial["oracle_error"] = trial.get("status"), "oracle_error", str(error)
        return []


def reduce(campaign, backend, failure, record_trial):
    """Try the empty policy first; every accepted removal is executed again."""
    trial = backend.run(campaign, failure["bound"], {})
    wanted = failure["violations"][0]["rule"]
    issues = oracle(trial)
    accepted = trial["status"] == "complete" and wanted in {v["rule"] for v in issues}
    record_trial(dict(phase="reduce_batch", bound=failure["bound"], constraints={}, accepted=accepted, trial=trial))
    if not accepted:
        result = reduce_failure(campaign, backend, failure, record_trial, oracle=oracle)
        result["candidates_rechecked"] += 1
        result["batch_candidates_rechecked"] = 1
        return result
    before = dict(executed_grants=len(failure["trial"]["decisions"]), constraints=len(failure["constraints"]), restarts=0)
    return dict(status="reduced" if before["constraints"] else "no_verified_reduction", before=before,
                after=dict(executed_grants=len(trial["decisions"]), constraints=0, restarts=0), candidates_rechecked=1,
                constraints={}, trial=trial, fault_candidates_rechecked=0, campaign=campaign.__dict__, restart_at=None,
                failure_rule=wanted, minimality="empty_constraint_set_rechecked", batch_candidates_rechecked=1)


def deploy(build_dir, target, remote_root, programs, licenses=()):
    """Stage owned binaries into a content-addressed private guest directory."""
    build_dir = Path(build_dir).resolve()
    # Apply the same target/path validation before running any SSH command.
    SyncBackend(build_dir, target, remote_root)
    names = ["interleave-mutex-runner", "libinterleave-mutex.so", *programs, *licenses]
    if not programs or len(names) != len(set(names)) or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", n) for n in names):
        raise ValueError("Deployment needs distinct application/license basenames")
    hashes = {}
    for name in names:
        file = build_dir/name
        if file.resolve().parent != build_dir or not file.is_file() or file.stat().st_size > 64 * 1024 * 1024:
            raise ValueError("Deployment input is missing or outside the build directory")
        with file.open("rb") as stream:
            if name not in licenses and stream.read(4) != b"\x7fELF":
                raise ValueError("Deployment input must be a compiled ELF binary")
        hashes[name] = hashlib.sha256(file.read_bytes()).hexdigest()
    release = digest(hashes)[:16]
    remote = remote_root.rstrip("/") + "/release-" + release
    ssh = ssh_command(target)
    subprocess.run(ssh + ["umask 077\nmkdir -p " + shlex.quote(remote)], capture_output=True, check=True, timeout=30)
    for name in names:
        destination = shlex.quote(remote + "/" + name)
        command = "cat > " + destination + " && chmod " + ("400 " if name in licenses else "500 ") + destination
        with (build_dir/name).open("rb") as stream:
            subprocess.run(ssh + [command], stdin=stream, capture_output=True, check=True, timeout=60)
    with SyncBackend(build_dir, target, remote) as backend:
        for name in programs:
            backend.describe(SyncCampaign(name, 1))
    return dict(status="deployed_and_hash_verified", remote_dir=remote, files=hashes,
                scope="Binary hashes and QNX coordinator ABI verified; application execution requires a campaign")
