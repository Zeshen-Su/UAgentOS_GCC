"""Read-only Android bridge check. A fresh echo verifies shell round-trip only."""
from __future__ import annotations

import secrets
import socket
from dataclasses import dataclass
from time import monotonic

from modules.device_fabric.adapters.adb import AdbAdapter
from modules.device_fabric.adapters.base import DeviceRecord


@dataclass(frozen=True)
class ProbeResult:
    state: str
    bridge_open: bool = False
    confirmed: bool = False


class AdbReplyError(Exception):
    pass


def _read_exact(sock: socket.socket, size: int, deadline: float) -> bytes:
    data = bytearray()
    while len(data) < size:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        sock.settimeout(remaining)
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise EOFError
        data.extend(chunk)
    return bytes(data)


def _request(sock: socket.socket, command: str, deadline: float) -> None:
    payload = command.encode("utf-8")
    if len(payload) > 0xFFFF:
        raise ValueError("ADB request too large")
    sock.sendall(f"{len(payload):04x}".encode("ascii") + payload)
    status = _read_exact(sock, 4, deadline)
    if status != b"OKAY":
        raise AdbReplyError


def check_phone(
    target: str,
    records: list[DeviceRecord],
    *,
    port: int = 5037,
    timeout: float = 2.0,
) -> ProbeResult:
    """Use a fresh discovery snapshot. Never substitute another connected phone."""
    if not target or timeout <= 0:
        raise ValueError("A device serial and positive timeout are required")
    matches = [r for r in records if r.transport == "adb"
               and r.kind == "phone" and r.address == target]
    if not matches:
        if any(r.id == "adb:unavailable" for r in records):
            return ProbeResult("discovery_error")
        return ProbeResult("missing")
    if len(matches) != 1:
        return ProbeResult("ambiguous")
    if matches[0].status != "device":
        return ProbeResult(matches[0].status)

    # Use a new transport and a new challenge even if the serial did not change.
    challenge = secrets.token_hex(16)
    opened = False
    deadline = monotonic() + timeout
    try:
        with socket.create_connection(("127.0.0.1", port), timeout) as sock:
            _request(sock, f"host:transport:{target}", deadline)
            opened = True
            _request(sock, f"shell:echo {challenge}", deadline)
            # Legacy shell output ends at EOF. Bound the reply and require
            # exactly the current nonce, allowing either LF or CRLF.
            reply = bytearray()
            while len(reply) < len(challenge) + 3:
                try:
                    reply.extend(_read_exact(sock, 1, deadline))
                except EOFError:
                    break
            if not reply:
                return ProbeResult("no_output", opened)
            token = challenge.encode("ascii")
            if reply not in (token + b"\n", token + b"\r\n"):
                return ProbeResult("mismatched_output", opened)
            return ProbeResult("confirmed", opened, True)
    except TimeoutError:
        return ProbeResult("timeout", opened)
    except EOFError:
        return ProbeResult("interrupted", opened)
    except AdbReplyError:
        return ProbeResult("shell_rejected" if opened else "transport_rejected", opened)
    except OSError:
        return ProbeResult("connection_error", opened)


def probe_registered_phone(serial: str) -> ProbeResult:
    """Probe a specific serial through the default local ADB server."""
    return check_phone(serial, AdbAdapter().discover())
