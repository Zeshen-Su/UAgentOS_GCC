"""Real loopback sockets with a simulated ADB server. No phone required."""
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest

from modules.device_fabric.adapters.adb import AdbAdapter
from modules.hardware.adapters.phone_probe import check_phone


def listing(*rows):
    return AdbAdapter().parse_listing(
        0, "List of devices attached\n" + "\n".join(rows), ""
    )


ONLINE = listing("phone-A device transport_id:1")


def command(stream):
    size = int(stream.read(4), 16)
    return stream.read(size)


def serve(listener, behavior, challenges):
    conn, _ = listener.accept()
    with conn, conn.makefile("rb") as stream:
        conn.settimeout(2)
        assert command(stream) == b"host:transport:phone-A"
        if behavior == "reject":
            conn.sendall(b"FAIL")
            return
        conn.sendall(b"OKAY")
        request = command(stream)
        assert request.startswith(b"shell:echo ")
        nonce = request.split()[-1]
        challenges.append(nonce)
        if behavior == "cut":
            conn.sendall(b"OK")
            return
        if behavior == "reject_shell":
            conn.sendall(b"FAIL")
            return
        conn.sendall(b"OKAY")
        if behavior == "silent":
            time.sleep(0.4)
        elif behavior == "stale":
            conn.sendall(challenges[0] + b"\n")
        elif behavior == "extra":
            conn.sendall(nonce + b"\nX")
        elif behavior == "fragmented":
            conn.sendall(nonce[:5])
            conn.sendall(nonce[5:] + b"\r\n")
        elif behavior == "echo":
            conn.sendall(nonce + b"\n")
        else:
            assert behavior == "empty"


@contextmanager
def bridge():
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(2)
        challenges = []

        def run(behavior, records=ONLINE):
            future = pool.submit(serve, listener, behavior, challenges)
            result = check_phone("phone-A", records, port=listener.getsockname()[1],
                                 timeout=0.2 if behavior == "silent" else 2)
            future.result(timeout=4)
            return result

        yield run, challenges


@pytest.mark.parametrize("state", ["offline", "unauthorized", "recovery"])
def test_unavailable_phone_has_no_active_capabilities(state):
    records = listing(f"phone-A {state}")
    assert not records[0].capabilities
    result = check_phone("phone-A", records, port=0)
    assert result.state == state and not result.confirmed


def test_other_phone_does_not_replace_missing_target():
    records = listing("phone-B device")
    assert check_phone("phone-A", records, port=0).state == "missing"


def test_discovery_failure_differs_from_empty_list():
    failed = AdbAdapter().parse_listing(1, "", "unavailable")
    assert check_phone("phone-A", failed, port=0).state == "discovery_error"
    assert check_phone("phone-A", listing(), port=0).state == "missing"


def test_duplicate_serial_is_ambiguous():
    devices = listing("phone-A device", "phone-A offline")
    assert check_phone("phone-A", devices, port=0).state == "ambiguous"


@pytest.mark.parametrize("behavior,state,opened", [
    ("reject", "transport_rejected", False),
    ("reject_shell", "shell_rejected", True),
    ("cut", "interrupted", True),
    ("empty", "no_output", True),
    ("silent", "timeout", True),
    ("extra", "mismatched_output", True),
])
def test_unconfirmed_calls(behavior, state, opened):
    with bridge() as (run, _):
        result = run(behavior)
        assert (result.state, result.bridge_open, result.confirmed) == (state, opened, False)


def test_disconnect_reconnect_checks_fresh_response():
    with bridge() as (run, challenges):
        before = run("echo")
        cut = run("cut")
        after = listing("phone-B device", "phone-A device transport_id:7")
        stale = run("stale", after)
        current = run("fragmented", after)
        assert [r.state for r in (before, cut, stale, current)] == [
            "confirmed", "interrupted", "mismatched_output", "confirmed"
        ]
        assert [r.confirmed for r in (before, cut, stale, current)] == [
            True, False, False, True
        ]
        assert len(set(challenges)) == 4


def test_endpoint_change_requires_fresh_call():
    # Keep the old port bound after closing its listening socket so another
    # process cannot accidentally become the target of the failed call.
    with socket.socket() as old, socket.socket() as new, ThreadPoolExecutor(1) as pool:
        old.bind(("127.0.0.1", 0))
        new.bind(("127.0.0.1", 0))
        old_port = old.getsockname()[1]
        new_port = new.getsockname()[1]
        challenges = []
        for endpoint, port in [(old, old_port), (new, new_port)]:
            endpoint.listen()
            endpoint.settimeout(3)
            future = pool.submit(serve, endpoint, "echo", challenges)
            result = check_phone("phone-A", ONLINE, port=port)
            future.result(timeout=4)
            assert result.confirmed
            if port == old_port:
                old.close()
                with socket.socket() as reserved:
                    reserved.bind(("127.0.0.1", old_port))
                    failed = check_phone("phone-A", ONLINE, port=old_port, timeout=0.4)
                    assert not failed.confirmed and not failed.bridge_open
                    assert failed.state in {"timeout", "connection_error"}
        assert len(set(challenges)) == 2
