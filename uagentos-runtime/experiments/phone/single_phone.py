"""Compare two reads on one phone without storing package names or serials."""
import argparse
import json
from time import monotonic_ns, sleep

from target_query import AndroidMiHomeAdapter, query_target


def describe(obs):
    return {
        "state": obs.state,
        "discovery_ms": obs.discovery_ms,
        "query_ms": obs.query_ms,
        "count": None if obs.packages is None else len(obs.packages),
        "reason": obs.error if obs.state == "unavailable" else None,
    }


def compare(before, after):
    if before.serial != after.serial:
        raise ValueError("The phone changed")
    if before.state != "returned" or after.state != "returned":
        return {"comparable": False}
    old, new = set(before.packages), set(after.packages)
    return {"comparable": True, "added": len(new - old), "removed": len(old - new)}


def observe(serial, seconds, emit):
    start = monotonic_ns()
    first = query_target(serial)
    emit({"phase": "baseline", **describe(first)})
    if first.state != "returned":
        return
    lost = False
    while monotonic_ns() - start < seconds * 1_000_000_000:
        sleep(0.5)
        current = query_target(serial)
        if current.state == "missing" or (
                current.state == "unavailable" and current.error == "offline"):
            lost = True
        record = describe(current)
        record["elapsed_ms"] = (monotonic_ns() - start) / 1_000_000
        if lost and current.state == "returned":
            emit({"phase": "after_reconnect", **record, **compare(first, current)})
            return
        emit({"phase": "waiting_for_return" if lost else "before_disconnect", **record})
    emit({"phase": "expired", "observed_disconnect": lost})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--observe", action="store_true", help="Monitor one authorized phone")
    args = parser.parse_args()
    def emit(data):
        print(json.dumps(data), flush=True)

    listing = AndroidMiHomeAdapter._run(["adb", "devices"]).stdout
    rows = [row.split() for row in listing.splitlines()[1:] if row.strip()]
    emit({"devices": len(rows), "states": [r[1] for r in rows if len(r) > 1]})
    if not rows:
        emit({"phase": "preflight", "state": "missing", "query_ms": None})
    elif args.observe and len(rows) == 1 and rows[0][1:] == ["device"]:
        observe(rows[0][0], args.seconds, emit)


if __name__ == "__main__":
    main()
