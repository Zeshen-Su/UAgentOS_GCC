"""Single-phone tests with simulated ADB responses."""
import subprocess
from unittest.mock import patch

import pytest

from single_phone import AndroidMiHomeAdapter, observe


def response(output):
    return subprocess.CompletedProcess([], 0, output, "")


def run(replies):
    records = []
    with patch.object(AndroidMiHomeAdapter, "_run", side_effect=replies), \
         patch("single_phone.sleep"):
        observe("phone-A", 10, records.append)
    return records


online = response("List of devices attached\nphone-A\tdevice\n")
missing = response("List of devices attached\n")
offline = response("List of devices attached\nphone-A\toffline\n")
packages = response("package:demo.a\npackage:demo.b\n")


@pytest.mark.parametrize("lost", [offline, missing])
def test_reconnect(lost):
    records = run([online, packages, lost, online, response("package:demo.b\npackage:demo.c\n")])
    assert records[1]["query_ms"] is None
    assert records[2]["phase"] == "after_reconnect"
    assert records[2]["added"] == records[2]["removed"] == 1
    assert "demo." not in str(records)


@pytest.mark.parametrize("reply, expected", [
    (subprocess.TimeoutExpired("pm", 30), "timeout"),
    (RuntimeError("query denied"), "query_failed"),
    (response(""), "empty"),
    (response("Error: unavailable"), "invalid_reply"),
])
def test_first_reply_not_usable(reply, expected):
    records = run([online, packages, missing, online, reply, online, packages])
    assert records[2]["state"] == expected
    assert records[2]["phase"] == "waiting_for_return" and records[2]["query_ms"] is not None
    assert records[3]["phase"] == "after_reconnect"
    assert records[3]["added"] == records[3]["removed"] == 0


def test_missing_at_start():
    assert run([missing])[0]["state"] == "missing"


def test_no_disconnect_seen():
    with patch("single_phone.monotonic_ns", side_effect=[0, 11_000_000_000]):
        records = run([online, packages])
    assert records[-1] == {"phase": "expired", "observed_disconnect": False}


def test_online_does_not_imply_packages_returned():
    def sequence():
        return [online, packages, offline, online, subprocess.TimeoutExpired("pm", 30),
                online, packages]

    adapter = AndroidMiHomeAdapter(serial="phone-A")
    with patch.object(adapter, "_run", side_effect=sequence()):
        legacy = [adapter.probe() for _ in range(4)]
    records = run(sequence())
    assert legacy[2]["ok"] is True
    assert "timed out" in legacy[2]["packages"]["phone-A"]["error"]
    assert records[2]["state"] == "timeout"
    assert records[2]["phase"] == "waiting_for_return"
    assert records[3]["phase"] == "after_reconnect"
    print("Simulated ADB replies. Old probe on timeout:", legacy[2])
    print("Single phone trace:", [(r["phase"], r["state"]) for r in records])
