"""Host command routing only; these checks neither install nor execute QNX."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import pytest


@pytest.mark.parametrize('cached,requested,expected', [
    (False, None, 'Release'), (True, None, None), (True, 'RelWithDebInfo', 'RelWithDebInfo')])
def test_sdk_build_preserves_existing_configuration_unless_requested(tmp_path, monkeypatch, cached, requested, expected):
    script = Path(__file__).resolve().parents[1] / 'tools/build_qnx.py'
    spec = importlib.util.spec_from_file_location('sdk_build', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    host, target, build = tmp_path/'host', tmp_path/'target', tmp_path/'build'
    (host/'usr/bin').mkdir(parents=True)
    target.mkdir()
    for name in ['q++', 'qcc']:
        (host/'usr/bin'/name).touch()
    if cached:
        build.mkdir()
        (build/'CMakeCache.txt').write_text('CMAKE_BUILD_TYPE:STRING=Debug\n')
    monkeypatch.setenv('QNX_HOST', str(host))
    monkeypatch.setenv('QNX_TARGET', str(target))
    commands = []
    def command(argv, **kwargs):
        commands.append(argv)
        return subprocess.CompletedProcess(argv, 0)
    monkeypatch.setattr(module.subprocess, 'run', command)
    monkeypatch.setattr(sys, 'argv', [str(script), '--build-dir', str(build)] +
                        (['--build-type', requested] if requested else []))
    assert module.main() == 0
    options = [arg for arg in commands[0] if arg.startswith('-DCMAKE_BUILD_TYPE=')]
    assert options == (['-DCMAKE_BUILD_TYPE='+expected] if expected else [])
    assert commands[1] == ['cmake', '--build', str(build), '--parallel', '1']
