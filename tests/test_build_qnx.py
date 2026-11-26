from pathlib import Path
import sys

import pytest

from tools import build_qnx


@pytest.mark.parametrize("selection", ["sourced", "explicit", "cached"])
def test_qnx_build_respects_explicit_then_sourced_then_cached_sdk(tmp_path, monkeypatch, selection):
    project = tmp_path / "project"
    cache = project / ".cache/qnx800"
    sourced = tmp_path / "sourced-sdk"
    standard = tmp_path / "user/qnx800"
    for root in (cache, sourced, standard):
        binary = root / "host/linux/x86_64/usr/bin"; binary.mkdir(parents=True)
        for name in ("q++", "qcc"):
            (binary / name).touch()
        (root / "target/qnx").mkdir(parents=True)
        (root / "qnxsdp-env.sh").touch()
    monkeypatch.setattr(build_qnx, "ROOT", project)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "user")
    if selection == "cached":
        monkeypatch.delenv("QNX_HOST", raising=False); monkeypatch.delenv("QNX_TARGET", raising=False)
    else:
        monkeypatch.setenv("QNX_HOST", str(sourced / "host/linux/x86_64"))
        monkeypatch.setenv("QNX_TARGET", str(sourced / "target/qnx"))
    monkeypatch.setattr(sys, "argv", ["build_qnx.py"] + (["--sdk-root", str(cache)] if selection == "explicit" else []))
    commands = []
    monkeypatch.setattr(build_qnx.subprocess, "run", lambda command, **_: commands.append(command))
    assert build_qnx.main() == 0
    assert len(commands) == 2
    if selection == "sourced":
        assert commands[0][0] == "cmake"
    else:
        assert commands[0][0] == "bash" and commands[0][4] == str(cache / "qnxsdp-env.sh")


@pytest.mark.parametrize("cached,requested,expected", [
    (False, None, "Release"), (True, None, None), (True, "RelWithDebInfo", "RelWithDebInfo")])
def test_sdk_build_preserves_existing_configuration_unless_requested(tmp_path, monkeypatch, cached, requested, expected):
    # Command routing only; no SDK installation or QNX execution.
    host, target, build = tmp_path / "host", tmp_path / "target", tmp_path / "build"
    (host / "usr/bin").mkdir(parents=True)
    target.mkdir()
    for name in ["q++", "qcc"]:
        (host / "usr/bin" / name).touch()
    if cached:
        build.mkdir()
        (build / "CMakeCache.txt").write_text("CMAKE_BUILD_TYPE:STRING=Debug\n")
    monkeypatch.setenv("QNX_HOST", str(host))
    monkeypatch.setenv("QNX_TARGET", str(target))
    commands = []
    monkeypatch.setattr(build_qnx.subprocess, "run", lambda command, **_: commands.append(command))
    monkeypatch.setattr(sys, "argv", ["build_qnx.py", "--build-dir", str(build)] +
                        (["--build-type", requested] if requested else []))
    assert build_qnx.main() == 0
    options = [arg for arg in commands[0] if arg.startswith("-DCMAKE_BUILD_TYPE=")]
    assert options == (["-DCMAKE_BUILD_TYPE=" + expected] if expected else [])
    assert commands[1] == ["cmake", "--build", str(build), "--parallel", "1"]
