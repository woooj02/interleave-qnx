#!/usr/bin/env python3
"""Install the licensed SDK after one private, local myQNX sign-in."""
from contextlib import contextmanager
import argparse
import getpass
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache/qnx-software-center"
BASELINE = "com.qnx.qnx800"
QEMU_PACKAGE = BASELINE + ".quickstart.qemu"


@contextmanager
def credential_options(cache, account, password):
    """QSC's options-file interface avoids its command-line password logging."""
    if (not account or not password or any(ch in account + password for ch in "\r\n\0")
            or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", account)):
        raise ValueError("Use an account email and a nonempty, single-line password")
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="auth-", dir=cache) as directory:
        options = Path(directory) / "credentials.options"
        descriptor = os.open(options, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            stream.write("-myqnx.user\n" + account + "\n-myqnx.password\n" + password + "\n")
        yield options


def run_client(client, options, arguments, log, account, password):
    command = [str(client), "@" + str(options), *arguments]
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        output, _ = child.communicate(timeout=3600)
    except BaseException:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.communicate()
        raise
    # Never copy an echoed password or account email into our diagnostic log.
    output = output.replace(password, "[redacted]").replace(account, "[account]")
    output = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[account]", output)
    log.write_text(output)
    log.chmod(0o600)
    if child.returncode:
        raise RuntimeError("QNX client failed; inspect the private " + log.name + " log locally")


def find_client(override):
    candidates = [override] if override else [
        CACHE / "install/qnxsoftwarecenter/qnxsoftwarecenter_clt",
        Path.home() / "qnx/qnxsoftwarecenter/qnxsoftwarecenter_clt",
        Path.home() / "qnxinstall/qnxsoftwarecenter/qnxsoftwarecenter_clt",
    ]
    client = next((path.expanduser().resolve() for path in candidates
                   if path and path.expanduser().is_file()), None)
    if not client:
        raise ValueError("Install QNX Software Center first, or supply --client")
    return client


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=Path)
    parser.add_argument("--destination", type=Path, default=ROOT / ".cache/qnx800")
    args = parser.parse_args(argv)
    if not sys.stdin.isatty():
        raise ValueError("Run this command in your local terminal; keep your password out of chat")
    client = find_client(args.client)
    destination = args.destination.expanduser().resolve()
    environment = destination / "qnxsdp-env.sh"
    if destination.exists() and any(destination.iterdir()) and not environment.is_file():
        raise ValueError("The destination is nonempty and is not a recognized SDK; no files were removed")
    os.umask(0o077)
    CACHE.mkdir(parents=True, exist_ok=True)
    account_file = CACHE / "account-email"
    account = account_file.read_text().strip() if account_file.is_file() else input("myQNX account email: ").strip()
    password = getpass.getpass("myQNX password (hidden; sent only to QNX): ")
    receipt = CACHE / "sdk-setup.json"
    # Remove a previous success claim before starting a new installation attempt.
    receipt.write_text(json.dumps({"schema_version": 1, "status": "in_progress"}) + "\n")
    def interrupted(_signum, _frame):
        raise KeyboardInterrupt
    previous = signal.signal(signal.SIGTERM, interrupted)
    try:
        with credential_options(CACHE, account, password) as options:
            stages = [
                ("Synchronizing and activating your assigned license", "activation",
                 ["-syncLicenseKeys", "-activateAll"]),
                ("Fetching the QNX 8 package catalog", "catalog", ["-mirrorBaseline", "qnx800"]),
            ]
            if not environment.is_file():
                stages.append(("Installing QNX SDP 8", "sdk",
                               ["-destination", str(destination), "-installBaseline", BASELINE]))
            stages += [
                ("Installing the official QEMU quickstart image", "qemu",
                 ["-destination", str(destination), "-installPackage", QEMU_PACKAGE]),
                ("Verifying the installed SDK files", "verification",
                 ["-destination", str(destination), "-verifyInstallation"]),
                ("Recording installed package versions", "packages",
                 ["-destination", str(destination), "-listInstalledRoots"]),
            ]
            for message, name, arguments in stages:
                print(message + "…", flush=True)
                run_client(client, options, arguments, CACHE / (name + ".log"), account, password)
        if (not environment.is_file() or not any(destination.glob("host/**/usr/bin/q++"))
                or not (destination / "images/qemu/unpack_qemu_image.sh").is_file()):
            raise RuntimeError("SDK setup did not produce the required compiler and QEMU image")
        receipt.write_text(json.dumps({"schema_version": 1, "status": "sdk_installed_native_unverified",
                                       "baseline": BASELINE, "qemu_package": QEMU_PACKAGE}, indent=2) + "\n")
    except BaseException:
        receipt.write_text(json.dumps({"schema_version": 1, "status": "incomplete"}) + "\n")
        raise
    finally:
        signal.signal(signal.SIGTERM, previous)
    print("SDK and QEMU image installed. Credentials file removed. Native build and execution remain to be verified.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("SDK setup interrupted; temporary credentials removed.", file=sys.stderr)
        raise SystemExit(2)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print("SDK setup incomplete: " + str(error), file=sys.stderr)
        raise SystemExit(2)
