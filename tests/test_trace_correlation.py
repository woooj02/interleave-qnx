from copy import deepcopy

import pytest

from tools.correlate_trace import correlate


# Synthetic decoder fixture: never used as native acceptance evidence.
TRACE = '''t:0x1 CPU:00 PROCESS :PROCCREATE ppid:100 pid:101
t:0x2 CPU:00 THREAD :THRUNNING pid:100 tid:1
t:0x3 CPU:00 KER_EXIT :MSG_RECEIVEV/14
 rcvid:0x00000007
 rmsg[0]:"" (0x00000001 0x00000001 0x00000000)
 info->pid:101
t:0x4 CPU:00 KER_CALL :MSG_REPLYV/15
 rcvid:0x00000007
 smsg[0]:"" (0x00000001 0x00000004 0x00000000)
t:0x5 CPU:00 KER_EXIT :MSG_REPLYV/15 ret_val:0 empty:0x00000000
t:0x6 CPU:00 PROCESS :PROCDESTROY ppid:100 pid:101
'''
REPLAY = {"platform": "qnx", "trials": [{"attempt": 1, "trial": {
    "platform": "qnx", "control_transport": "qnx-msgsend", "scenario": "registry", "trial_id": 42,
    "processes": {"registry": 101}, "fault_decisions": [],
    "decisions": [{"actor": 0, "incarnation": 1, "receive_handle": 0x4001000000000007}],
}}]}


def test_trace_links_successful_reply_to_receive_and_process_lifetime(tmp_path):
    decoded = tmp_path / "decoded.txt"
    decoded.write_text(TRACE)
    result = correlate(REPLAY, decoded)
    assert result["corroborated"]
    attempt = result["attempts"][0]
    assert attempt["expected_grants"] == attempt["observed_grants"] == 1
    assert attempt["grants"][0]["reply_exit_line"] > attempt["grants"][0]["receive_line"]
    assert "upper bits are not corroborated" in result["receive_id_limit"]


@pytest.mark.parametrize("original,replacement", [
    ("ret_val:0 empty:", "ret_val:1 empty:"),  # A failed reply is not a grant.
    ("info->pid:101", "info->pid:102"),  # A reused low handle in another process is insufficient.
    ("THRUNNING pid:100", "THRUNNING pid:200"),  # Coordinator context must agree with the parent.
    ("PROCDESTROY ppid:100 pid:101", "PROCDESTROY ppid:100 pid:102"),
    ("0x00000001 0x00000004 0x00000000", "0x00000001 0x00000004 0x00000001"),
])
def test_trace_missing_or_mismatched_evidence_does_not_corroborate(tmp_path, original, replacement):
    decoded = tmp_path / "decoded.txt"
    decoded.write_text(TRACE.replace(original, replacement))
    assert not correlate(REPLAY, decoded)["corroborated"]


def test_trace_rejects_ambiguous_process_reuse_between_trials(tmp_path):
    decoded = tmp_path / "decoded.txt"
    decoded.write_text(TRACE)
    replay = deepcopy(REPLAY)
    replay["trials"].append(deepcopy(replay["trials"][0]))
    with pytest.raises(ValueError, match="ambiguous"):
        correlate(replay, decoded)


def test_trace_rejects_host_evidence(tmp_path):
    with pytest.raises(ValueError, match="native"):
        correlate({"platform": "posix-process"}, tmp_path / "not-read.txt")
