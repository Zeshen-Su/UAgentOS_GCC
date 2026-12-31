"""Exercise existing Android adapter via simulated adb CLI replies, no handset."""
import subprocess
from unittest.mock import patch

import pytest

from modules.hardware.adapters.android_mihome import AndroidMiHomeAdapter


def probe(state, query_reply=None):
    device_lines = f"phone-A\t{state}\n" if state else ""
    devices = subprocess.CompletedProcess(
        ["adb", "devices"], 0, "List of devices attached\n" + device_lines, ""
    )
    responses = [devices]
    if query_reply is not None:
        responses.append(query_reply if isinstance(query_reply, Exception)
                         else subprocess.CompletedProcess([], 0, query_reply, ""))
    adapter = AndroidMiHomeAdapter(serial="phone-A")
    with patch.object(adapter, "_run", side_effect=responses) as cli:
        observed = adapter.probe()
        calls = [c.args[0] for c in cli.call_args_list]
    assert calls[0] == ["adb", "devices"]
    if query_reply is not None:
        assert calls[1:] == [["adb", "-s", "phone-A", "shell", "pm", "list", "packages"]]
    else:
        assert len(calls) == 1
    print(state or "missing", observed)
    return observed


@pytest.mark.parametrize("state", ["offline", "unauthorized", ""])
def test_skip_unavailable(state):
    result = probe(state)
    assert result["devices"] == [] and result["packages"] == {}


def test_reconnect_gets_updated_list():
    first = probe("device", "package:org.example.old\n")
    lost = probe("offline")
    last = probe("device", "package:org.example.new\n")
    assert first["packages"]["phone-A"] == ["org.example.old"]
    assert not lost["packages"]
    assert last["packages"]["phone-A"] == ["org.example.new"]


def test_empty_list():
    result = probe("device", "")
    assert result["devices"] == ["phone-A"]
    assert result["packages"]["phone-A"] == []


def test_timeout_visible_in_device_result():
    result = probe("device", subprocess.TimeoutExpired("pm list packages", 30))
    assert "timed out" in result["packages"]["phone-A"]["error"]


def test_query_rejected():
    result = probe("device", RuntimeError("query denied"))
    assert result["packages"]["phone-A"] == {"error": "query denied"}
