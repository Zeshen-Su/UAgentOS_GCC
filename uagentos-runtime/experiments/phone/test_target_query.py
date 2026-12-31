"""Synthetic ADB replies; neither real phones nor timing samples are needed."""
import subprocess
from unittest.mock import patch

import pytest

from target_query import AndroidMiHomeAdapter, query_target

A, B = "phone-A", "phone-B"


def reply(text):
    return subprocess.CompletedProcess([], 0, text, "")


def listing(state, second=True):
    rows = [B + "\tdevice"] if second else []
    if state:
        rows.append(A + "\t" + state)
    return reply("List of devices attached\n" + "\n".join(rows) + "\n")


def query(serial):
    return ["adb", "-s", serial, "shell", "pm", "list", "packages"]


def test_compare_inventory_with_target_query():
    # Both calls see the same discovery response.
    devices = listing("offline")
    with patch.object(AndroidMiHomeAdapter, "_run", side_effect=[
        devices, reply("package:org.example.other\n"), devices
    ]) as run:
        before = AndroidMiHomeAdapter(serial=A).probe()
        after = query_target(A)
    assert before["ok"] and before["packages"] == {B: ["org.example.other"]}
    assert after.state == "unavailable" and after.error == "offline"
    assert after.query_ms is None and after.packages is None
    assert [c.args[0] for c in run.call_args_list] == [
        ["adb", "devices"], query(B), ["adb", "devices"]]
    print("A offline, B online. Inventory:", before, "Target:", after)


def test_drop_and_reconnect_with_another_phone():
    with patch.object(AndroidMiHomeAdapter, "_run", side_effect=[
        listing("device"), reply("package:org.example.old\n"),
        listing("offline"), listing("device"), reply("package:org.example.new\n")
    ]) as run:
        first, lost, last = [query_target(A) for _ in range(3)]
    assert first.packages == ("org.example.old",)
    assert lost.packages is None and lost.query_ms is None
    assert last.packages == ("org.example.new",)
    assert [c.args[0] for c in run.call_args_list if "-s" in c.args[0]] == [query(A)] * 2
    print("Reconnect:", first, lost, last)


@pytest.mark.parametrize("status,expected", [
    ("unauthorized", "unavailable"), ("", "missing"),
    ("device\nphone-A\tdevice", "ambiguous"),
])
def test_skip_nonunique_or_unavailable(status, expected):
    with patch.object(AndroidMiHomeAdapter, "_run", return_value=listing(status)) as run:
        event = query_target(A)
    assert run.call_count == 1 and event.state == expected
    assert event.query_ms is None and event.packages is None


@pytest.mark.parametrize("result,state", [
    (reply(""), "empty"),
    (reply("Error: permission denied"), "invalid_reply"),
    (subprocess.TimeoutExpired("pm", 30), "timeout"),
    (RuntimeError("denied"), "query_failed"),
])
def test_distinguish_outcomes(result, state):
    with patch.object(AndroidMiHomeAdapter, "_run", side_effect=[listing("device"), result]) as run:
        event = query_target(A)
    assert run.call_args.args[0] == query(A)
    assert event.state == state and event.query_ms is not None
    assert event.packages == (() if state == "empty" else None)


def test_discovery_error():
    with patch.object(AndroidMiHomeAdapter, "_run", side_effect=OSError("adb unavailable")):
        event = query_target(A)
    assert event.state == "discovery_failed" and event.query_ms is None


def test_separate_clocks():
    # Synthetic ticks verify unit conversion and independent intervals only.
    with patch("target_query.monotonic_ns", side_effect=[0, 2_000_000, 4_000_000, 9_000_000]):
        with patch.object(AndroidMiHomeAdapter, "_run", side_effect=[
            listing("device"), reply("package:org.example.test\n")
        ]):
            event = query_target(A)
    assert event.discovery_ms == 2 and event.query_ms == 5
