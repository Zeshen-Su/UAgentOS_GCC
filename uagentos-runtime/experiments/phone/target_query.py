"""Read-only, serial-specific Android application query for reconnect checks."""
from dataclasses import asdict, dataclass
import json
from subprocess import TimeoutExpired
from time import monotonic_ns

from modules.hardware.adapters.android_mihome import AndroidMiHomeAdapter


@dataclass(frozen=True)
class Observation:
    serial: str
    state: str
    discovery_ms: float
    query_ms: float | None = None
    packages: tuple[str, ...] | None = None
    error: str | None = None


def elapsed(start):
    return (monotonic_ns() - start) / 1_000_000


def query_target(serial: str) -> Observation:
    """Discover on every call. Never use an earlier list or a fallback device."""
    if not serial or serial.strip() != serial or any(c.isspace() for c in serial):
        raise ValueError("Specify a single non-empty device serial")
    adapter = AndroidMiHomeAdapter(serial=serial)
    start = monotonic_ns()
    try:
        listing = adapter._run(["adb", "devices"]).stdout
    except (TimeoutExpired, OSError, RuntimeError) as exc:
        return Observation(serial, "discovery_failed", elapsed(start), error=str(exc))
    discovery_ms = elapsed(start)
    rows = [line.split() for line in listing.splitlines()]
    matches = [row[1] for row in rows if len(row) >= 2 and row[0] == serial]
    if len(matches) != 1:
        return Observation(serial, "ambiguous" if matches else "missing", discovery_ms)
    if matches[0] != "device":
        return Observation(serial, "unavailable", discovery_ms, error=matches[0])

    start = monotonic_ns()
    try:
        raw = adapter._adb(["shell", "pm", "list", "packages"], serial).stdout
    except (TimeoutExpired, OSError, RuntimeError) as exc:
        state = "timeout" if isinstance(exc, TimeoutExpired) else "query_failed"
        return Observation(serial, state, discovery_ms, elapsed(start), error=str(exc))
    query_ms = elapsed(start)
    lines = [s.strip() for s in raw.splitlines() if s.strip()]
    if any(not s.startswith("package:") or not s[8:].strip() for s in lines):
        return Observation(serial, "invalid_reply", discovery_ms, query_ms)
    packages = tuple(s[8:].strip() for s in lines)
    return Observation(serial, "returned" if packages else "empty",
                       discovery_ms, query_ms, packages)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial")
    args = parser.parse_args()
    print(json.dumps(asdict(query_target(args.serial)), ensure_ascii=False))
