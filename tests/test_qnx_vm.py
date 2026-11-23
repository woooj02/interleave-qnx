from types import SimpleNamespace

import pytest

from tools.qnx_vm import library_definitions, start


def test_qnx_image_uses_installed_library_sonames_not_version_guesses(tmp_path, monkeypatch):
    templates = tmp_path / "host/common/mkqnximage"
    for directory in ("inputs", "snippets", "opt_scripts"):
        (templates / directory).mkdir(parents=True)
    (templates / "snippets/ifs.builtin").write_text("lib/__LIBC__\nusr/lib/__LIBCPLUSPLUS__\n")
    # A dependency can occur only in an option script, as USB does in the SDK.
    (templates / "opt_scripts/usb").write_text("lib/__LIBUSBDI__\n")
    lib = tmp_path / "target/qnx/x86_64/lib"
    lib.mkdir(parents=True)
    for name in ("libc", "libc++", "libusbdi"):
        (lib / (name + ".so")).touch()
    sonames = {"libc": "libc.so.6", "libc++": "libc++.so.2", "libusbdi": "libusbdi.so.2"}
    def readelf(command, **kwargs):
        from pathlib import Path
        stem = Path(command[-1]).name.removesuffix(".so")
        return SimpleNamespace(stdout=" (SONAME) Library soname: [" + sonames[stem] + "]")
    monkeypatch.setattr("tools.qnx_vm.subprocess.run", readelf)
    definitions = library_definitions(tmp_path)
    assert "#define __LIBC__ libc.so.6" in definitions
    assert "#define __LIBCPLUSPLUS__ libc++.so.2" in definitions
    assert "#define __LIBUSBDI__ libusbdi.so.2" in definitions


def test_qnx_image_rejects_sdk_without_c_runtime(tmp_path):
    for directory in ("inputs", "snippets", "opt_scripts"):
        (tmp_path / "host/common/mkqnximage" / directory).mkdir(parents=True)
    with pytest.raises(ValueError, match="C runtime"):
        library_definitions(tmp_path)


def test_paused_vm_prevents_image_mutation(tmp_path, monkeypatch):
    monkeypatch.setattr("tools.qnx_vm.status", lambda _: {"status": "paused", "running": False})
    result = start(tmp_path / "not-read-sdk", tmp_path / "not-created-state")
    assert result["status"] == "paused"
    assert not (tmp_path / "not-created-state").exists()
