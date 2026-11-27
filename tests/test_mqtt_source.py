"""Pinned source preparation preserves modified files and rejects unsafe paths."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile

import pytest

ROOT=Path(__file__).resolve().parents[1]


def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value)
    return value


def source_fixture(tmp_path,monkeypatch,names):
    loader=module("mqtt_source",ROOT/"tools/fetch_mosquitto.py")
    raw=io.BytesIO()
    with tarfile.open(fileobj=raw,mode="w:gz") as archive:
        for name,content in names.items():
            value=content.encode();entry=tarfile.TarInfo("upstream/"+name);entry.size=len(value)
            archive.addfile(entry,io.BytesIO(value))
    manifest=dict(repository="https://github.com/qnx-ports/mosquitto",revision="a"*40,
                  archive_sha256=hashlib.sha256(raw.getvalue()).hexdigest())
    (tmp_path/"third_party").mkdir()
    (tmp_path/"third_party/mosquitto.json").write_text(json.dumps(manifest))
    (tmp_path/".cache/mosquitto").mkdir(parents=True)
    (tmp_path/".cache/mosquitto/source.tar.gz").write_bytes(raw.getvalue())
    monkeypatch.setattr(loader,"ROOT",tmp_path)
    return loader


def test_preparation_verifies_all_cached_source_without_overwriting_changes(tmp_path,monkeypatch):
    loader=source_fixture(tmp_path,monkeypatch,{"src/broker.c":"original","LICENSE.txt":"license"})
    source,_,count=loader.fetch()
    assert count==2 and loader.fetch(check=True)[0]==source
    (source/"src/broker.c").write_text("local edit")
    with pytest.raises(ValueError,match="differs"):
        loader.fetch()
    assert (source/"src/broker.c").read_text()=="local edit"


def test_preparation_rejects_parent_paths_before_writing(tmp_path,monkeypatch):
    loader=source_fixture(tmp_path,monkeypatch,{"../../outside":"invalid"})
    with pytest.raises(ValueError,match="archive member"):
        loader.fetch()
    assert not (tmp_path/"outside").exists()


def test_preparation_rejects_a_redirected_cache_directory(tmp_path,monkeypatch):
    loader=source_fixture(tmp_path,monkeypatch,{"src/broker.c":"original"})
    source=tmp_path/".cache/mosquitto"/("a"*40)
    source.mkdir();outside=tmp_path/"another-directory";outside.mkdir()
    (source/"src").symlink_to(outside,target_is_directory=True)
    with pytest.raises(ValueError,match="directory is a symbolic link"):
        loader.fetch()
    assert not (outside/"broker.c").exists()


def test_ssh_terminal_and_forward_options_precede_the_target_separator(monkeypatch):
    import sys
    monkeypatch.syspath_prepend(str(ROOT/"examples/mqtt"))
    value=module("qnx_mqtt",ROOT/"examples/mqtt/qnx_recovery.py")
    original=["ssh","-T","-o","BatchMode=yes","--","test-alias"]
    command=value.ssh_options(original,"-tt")
    assert command==["ssh","-o","BatchMode=yes","-tt","--","test-alias"]
    assert original[1]=="-T"
