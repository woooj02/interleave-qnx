"""Whole-trial manifests over a persistent local process or SSH session."""
from __future__ import annotations

import hashlib
from contextlib import suppress
import json
import os
from pathlib import Path
import re
import secrets
import select
import shlex
import signal
import subprocess
import time

from .engine import Campaign
from .sampling import MASK, POLICY


def ssh_command(target: str) -> list[str]:
    command = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
    configuration = os.environ.get("INTERLEAVE_SSH_CONFIG")
    if configuration:
        command.extend(["-F", str(Path(configuration).expanduser().resolve())])
    return command + ["--", target]


class Service:
    def __init__(self, command: list[str]):
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, start_new_session=True)
        self.buffer = b""
        self.next_id = 0

    def request(self, command: str, timeout: float = 30, **fields) -> dict:
        self.next_id += 1
        payload = json.dumps({"schema_version": 1, "request_id": self.next_id,
                              "command": command, **fields}, separators=(",", ":")).encode() + b"\n"
        if len(payload) > 65536:
            raise ValueError("Trial manifest exceeds the transport limit")
        try:
            self.process.stdin.write(payload)
            self.process.stdin.flush()
            deadline = time.monotonic() + timeout
            while b"\n" not in self.buffer:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([self.process.stdout], [], [], remaining)[0]:
                    raise TimeoutError("Target response timed out")
                data = os.read(self.process.stdout.fileno(), 65536)
                if not data:
                    raise ValueError("Target session ended; check the target binary and SSH configuration")
                self.buffer += data
                if len(self.buffer) > 2_000_000:
                    raise ValueError("Target response exceeds the transport limit")
            line, self.buffer = self.buffer.split(b"\n", 1)
            response = json.loads(line)
            if (not isinstance(response, dict) or response.get("schema_version") != 1
                    or type(response.get("schema_version")) is not int or type(response.get("request_id")) is not int
                    or response.get("request_id") != self.next_id):
                raise ValueError("Target response identity mismatch")
            if response.get("status") != "ok":
                raise ValueError("Target rejected the trial manifest or could not initialize it")
            return response
        except TimeoutError:
            raise
        except (BrokenPipeError, OSError) as error:
            raise ValueError("Target transport failed") from error

    def close(self):
        if self.process.poll() is None:
            try:
                self.request("quit", timeout=1)
                self.process.wait(timeout=1)
            except (ValueError, TimeoutError, subprocess.TimeoutExpired):
                try:
                    os.killpg(self.process.pid, signal.SIGTERM)
                    self.process.wait(timeout=4)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    if self.process.poll() is None:
                        os.killpg(self.process.pid, signal.SIGKILL)
                        self.process.wait(timeout=2)
        with suppress(OSError):
            self.process.stdin.close()
        self.process.stdout.close()


DEFAULT_POLICY = "continue_enabled_else_lowest_v1"
# Opt-in: a runner that the previous grant made runnable runs next at no switch cost (QNX mutex hand-off).
HANDOFF_POLICY = "qnx_wake_handoff_v1"
# Profiles whose behavior depends on QNX kernel services; each has its own runner pair.
QNX_ONLY = frozenset({"coid", "notify"})


def session_key(campaign: Campaign) -> str:
    return (campaign.scenario + ":" if campaign.scenario in QNX_ONLY else "") + campaign.variant


class ProcessBackend:
    completion_policy = DEFAULT_POLICY
    supports_fault_search = True

    def __init__(self, build_dir: Path, *, target: str | None = None, remote_dir: str | None = None,
                 runners: tuple[str, str] | None = None, completion_policy: str | None = None):
        if completion_policy not in {None, DEFAULT_POLICY, HANDOFF_POLICY}:
            raise ValueError("Unsupported completion policy")
        self.completion_policy = completion_policy or DEFAULT_POLICY
        self.build_dir = Path(build_dir)
        self.target = target
        self.remote_dir = remote_dir
        self.platform = "qnx" if target else "posix-process"
        self.sessions: dict[str, Service] = {}
        self.metadata: dict[str, dict] = {}
        if runners is not None and (
            not isinstance(runners, (tuple, list)) or len(runners) != 2
            or any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name)
                   for name in runners)
            or runners[0] == runners[1]
        ):
            raise ValueError("Runner selection requires two distinct executable basenames: faulty then fixed")
        self.runner_names = tuple(runners) if runners is not None else None
        if target:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", target):
                raise ValueError("Use a configured SSH host alias, without shell syntax")
            if not remote_dir or not remote_dir.startswith("/") or any(ch in remote_dir for ch in "\n\r\0"):
                raise ValueError("An absolute remote binary directory is required")
        elif remote_dir:
            raise ValueError("A remote directory requires an SSH target")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        for session in self.sessions.values():
            session.close()
        self.sessions.clear()

    def binary(self, campaign: Campaign) -> Path:
        if campaign.scenario in QNX_ONLY and not self.target:
            raise ValueError(f"The {campaign.scenario} profile requires actual QNX kernel execution")
        if self.runner_names:
            return self.build_dir / self.runner_names[campaign.variant == "fixed"]
        suffix = "before" if campaign.variant == "faulty" else "after"
        component = campaign.scenario if campaign.scenario in QNX_ONLY else "process"
        return self.build_dir / f"interleave-{component}-{suffix}"

    def session(self, campaign: Campaign) -> Service:
        key = session_key(campaign)
        if key in self.sessions:
            self._profile(campaign, self.metadata[key])
            return self.sessions[key]
        binary = self.binary(campaign)
        if self.target:
            remote = self.remote_dir.rstrip("/") + "/" + binary.name
            command = ssh_command(self.target) + [shlex.quote(remote) + " --serve"]
        else:
            if not binary.is_file():
                raise ValueError("Process runner missing; build the project first")
            command = [str(binary.resolve()), "--serve"]
        session = Service(command)
        try:
            # Attestation hashes the executable before the first reply. A
            # Debug binary on a CPU-limited guest can exceed a trial deadline;
            # this startup allowance never changes the campaign's trial limit.
            metadata = session.request("describe", timeout=120 if self.target else 30)["metadata"]
            if (metadata.get("platform") != self.platform or metadata.get("variant") != campaign.variant
                    or metadata.get("completion_policy") != DEFAULT_POLICY
                    or (self.completion_policy != DEFAULT_POLICY
                        and self.completion_policy not in metadata.get("completion_policies", []))
                    or not re.fullmatch(r"[0-9a-f]{64}", metadata.get("runner_sha256", ""))
                    or not isinstance(metadata.get("source_manifest"), dict)):
                raise ValueError("Target runner identity or source provenance mismatch")
            if self.target:
                if (metadata.get("system") != "QNX" or not metadata.get("release", "").startswith("8.")
                        or metadata.get("control_transport") != "qnx-msgsend"
                        or metadata.get("receive_handle_bytes") != 8):
                    raise ValueError("SSH target is not the required QNX 8 messaging backend")
            elif hashlib.sha256(binary.read_bytes()).hexdigest() != metadata["runner_sha256"]:
                raise ValueError("Process runner fingerprint mismatch")
            self._profile(campaign, metadata)
            self.metadata[key] = metadata
            self.sessions[key] = session
            return session
        except Exception:
            session.close()
            raise

    @staticmethod
    def _profile(campaign, metadata):
        profile = {"registry": 1, "gateway": 2, "coid": 4, "notify": 8}[campaign.scenario]
        if type(metadata.get("profiles")) is not int or not metadata["profiles"] & profile:
            raise ValueError("Target application does not support the requested contract profile")

    def fingerprint(self, campaign: Campaign) -> str:
        self.session(campaign)
        key = session_key(campaign)
        return self.metadata[key]["runner_sha256"]

    def fault_choices(self, campaign: Campaign) -> tuple[int, ...]:
        return campaign.fault_placements

    def run(self, campaign: Campaign, bound: int, constraints: dict[int, int], *, restart_at: int = 0,
            sampling_seed: int | None = None) -> dict:
        actors = 3 if campaign.scenario == "gateway" else 2
        if type(bound) is not int or not 0 <= bound <= campaign.max_preemptions:
            raise ValueError("Replay bound exceeds the declared campaign")
        if not isinstance(constraints, dict) or any(
            type(index) is not int or not 0 <= index < campaign.max_grants or
            type(actor) is not int or not 0 <= actor < actors for index, actor in constraints.items()
        ):
            raise ValueError("Invalid replay constraint")
        if type(restart_at) is not int or restart_at not in self.fault_choices(campaign):
            raise ValueError("Restart placement is outside the campaign domain")
        if sampling_seed is not None and (type(sampling_seed) is not int or not 0 <= sampling_seed <= MASK or constraints):
            raise ValueError("Sampling requires a uint64 seed and no explicit constraints")
        session = self.session(campaign)
        key = session_key(campaign)
        metadata = self.metadata[key]
        if sampling_seed is not None and metadata.get("sampling_policy") != POLICY:
            raise ValueError("Target runner lacks the required sampling policy; rebuild and deploy it")
        policy = self.completion_policy if sampling_seed is None else POLICY
        extra = {} if sampling_seed is None else {"sampling_seed": sampling_seed}
        request_policy = {"completion_policy": policy} if policy == HANDOFF_POLICY else {}
        started = time.perf_counter()
        trial_id = secrets.randbits(63) + 1
        transport_error = None
        try:
            response = session.request("trial", timeout=campaign.trial_timeout + 5,
                scenario=campaign.scenario, contract=campaign.contract, trial_id=trial_id,
                bound=bound, max_grants=campaign.max_grants, max_restarts=campaign.max_restarts,
                restart_at=restart_at, constraints=constraints, timeout_ms=max(100, int(campaign.trial_timeout * 1000)),
                **extra, **request_policy)
            trial = response["trial"]
        except (TimeoutError, ValueError) as error:
            session.close()
            self.sessions.pop(key, None)
            transport_error = "transport_timeout" if isinstance(error, TimeoutError) else "transport_error"
            trial = {"schema_version": 1, "platform": self.platform, "scenario": campaign.scenario,
                     "variant": campaign.variant, "status": transport_error, "observations": {},
                     "decisions": [], "completion_policy": policy, **extra,
                     "runner_sha256": metadata["runner_sha256"], "source_manifest": metadata["source_manifest"],
                     "restarts": None, "fault_decisions": [], "trace_available": False,
                     "transport_error": str(error), "trial_id": trial_id}
        if (trial.get("schema_version") != 1 or trial.get("platform") != self.platform
                or trial.get("trial_id") != trial_id
                or trial.get("variant") != campaign.variant or trial.get("scenario") != campaign.scenario
                or trial.get("runner_sha256") != metadata["runner_sha256"]
                or trial.get("completion_policy") != policy
                or trial.get("sampling_seed") != sampling_seed
                or (sampling_seed is not None and type(trial.get("sampling_seed")) is not int)
                or trial.get("source_manifest") != metadata["source_manifest"]):
            raise ValueError("Target trial identity or build changed")
        trial["duration_seconds"] = time.perf_counter() - started
        trial["restart_at"] = restart_at
        return trial
