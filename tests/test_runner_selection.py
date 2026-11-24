import pytest

from interleave.cli import main
from interleave.engine import Campaign
from interleave.process_backend import ProcessBackend


@pytest.mark.parametrize("names", [
    (), ("one",), ("one", "two", "three"), ("same", "same"),
    ("../outside", "second"), ("/absolute", "second"), ("first", "sub/second"),
    ("worker;echo", "second"), ("first\n", "second"), ("-option", "second"),
    (None, "second"), ("a" * 129, "second"), "two names",
])
def test_runner_selection_rejects_invalid_pairs_without_starting_a_process(tmp_path, monkeypatch, names):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("No process should start for an invalid selection")
    monkeypatch.setattr("interleave.process_backend.Service", forbidden)
    with pytest.raises(ValueError, match="two distinct executable basenames"):
        ProcessBackend(tmp_path, runners=names)


def test_explicit_selection_is_relative_to_the_build_and_remote_directory(tmp_path):
    names = ("component-before", "component-after")
    with ProcessBackend(tmp_path, runners=names) as local:
        assert local.binary(Campaign("registry", "faulty")) == tmp_path / names[0]
        assert local.binary(Campaign("gateway", "fixed")) == tmp_path / names[1]
        with pytest.raises(ValueError, match="actual QNX"):
            local.binary(Campaign("coid", "faulty"))
    with ProcessBackend(tmp_path, target="configured-qnx", remote_dir="/tmp/component", runners=names) as target:
        assert target.binary(Campaign("coid", "fixed")) == tmp_path / names[1]
    # Default discovery of the bundled profiles is unchanged.
    with ProcessBackend(tmp_path, target="configured-qnx", remote_dir="/tmp/component") as target:
        assert target.binary(Campaign("registry", "faulty")).name == "interleave-process-before"
        assert target.binary(Campaign("coid", "fixed")).name == "interleave-coid-after"


@pytest.mark.parametrize("command", ["deploy", "doctor", "audit", "review", "compare", "audit-schedulers"])
def test_unused_runner_options_are_not_silently_ignored(command, tmp_path, capsys):
    operands = {
        "audit": [str(tmp_path / "absent.json")],
        "review": [str(tmp_path / "absent"), "--output", str(tmp_path / "output")],
        "compare": [str(tmp_path / "before.json"), str(tmp_path / "after.json")],
        "audit-schedulers": [str(tmp_path / "absent.json")],
    }.get(command, [])
    assert main(["--runners", "a", "b", command, *operands]) == 2
    assert "only to process execution commands" in capsys.readouterr().err
    assert not (tmp_path / "output").exists()


def test_threaded_backend_cannot_ignore_executable_selection(tmp_path, capsys):
    assert main(["--backend", "threaded", "--runners", "a", "b", "run", str(tmp_path / "campaign.yaml"),
                 "--output", str(tmp_path / "output")]) == 2
    assert "requires the process or qnx-ssh" in capsys.readouterr().err
    assert not (tmp_path / "output").exists()
