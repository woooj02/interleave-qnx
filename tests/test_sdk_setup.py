from pathlib import Path
import subprocess

import pytest

from tools.install_sdk import credential_options, main, run_client


def test_sdk_credentials_are_private_and_removed_on_failure(tmp_path):
    account = "developer" + "@" + "example.invalid"
    with pytest.raises(RuntimeError):
        with credential_options(tmp_path, account, "test-password") as options:
            assert options.stat().st_mode & 0o777 == 0o600
            assert options.parent.stat().st_mode & 0o777 == 0o700
            assert options.read_text().splitlines() == [
                "-myqnx.user", account, "-myqnx.password", "test-password"]
            raise RuntimeError("simulated client failure")
    assert not list(tmp_path.glob("auth-*"))


@pytest.mark.parametrize("password", ["", "one\ntwo", "one\rtwo", "one\0two"])
def test_sdk_credentials_reject_options_file_injection(tmp_path, password):
    with pytest.raises(ValueError):
        with credential_options(tmp_path, "developer" + "@" + "example.invalid", password):
            pytest.fail("unsafe credential accepted")
    assert not list(tmp_path.glob("auth-*"))


def test_sdk_client_receives_only_options_path_and_redacts_log(tmp_path, monkeypatch):
    account = "developer" + "@" + "example.invalid"
    password = "test-password"
    seen = []
    class Client:
        returncode = 1
        def __init__(self, command, **kwargs):
            seen.extend(command)
            assert password not in " ".join(command) and account not in " ".join(command)
            assert kwargs["stdin"] == subprocess.DEVNULL
            assert Path(command[1][1:]).is_file()
        def communicate(self, timeout):
            return ("simulated failure: " + account + " " + password, None)
    monkeypatch.setattr(subprocess, "Popen", Client)
    log = tmp_path / "client.log"
    with pytest.raises(RuntimeError), credential_options(tmp_path, account, password) as options:
        run_client(Path("qnx-client"), options, ["-mirrorBaseline", "qnx800"], log, account, password)
    assert seen[-2:] == ["-mirrorBaseline", "qnx800"]
    assert password not in log.read_text() and account not in log.read_text()
    assert log.stat().st_mode & 0o777 == 0o600
    assert not list(tmp_path.glob("auth-*"))


def test_sdk_installer_requires_a_local_interactive_terminal(monkeypatch):
    import sys
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(ValueError, match="local terminal"):
        main([])


def test_failed_sdk_setup_clears_credentials_and_marks_receipt_incomplete(tmp_path, monkeypatch):
    import sys
    from tools import install_sdk
    cache = tmp_path / "private-cache"
    client = tmp_path / "client"
    client.touch()
    monkeypatch.setattr(install_sdk, "CACHE", cache)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "developer" + "@" + "example.invalid")
    monkeypatch.setattr(install_sdk.getpass, "getpass", lambda _: "test-password")
    def reject(*args):
        assert args[1].is_file()
        raise RuntimeError("simulated authorization failure")
    monkeypatch.setattr(install_sdk, "run_client", reject)
    with pytest.raises(RuntimeError, match="authorization"):
        main(["--client", str(client), "--destination", str(tmp_path / "sdk")])
    import json
    assert json.loads((cache / "sdk-setup.json").read_text())["status"] == "incomplete"
    assert not list(cache.glob("auth-*"))
