#!/usr/bin/env python3
"""Keep the Gemini-S1 OpenVela wall clock aligned with the host.

The Gemini-S1 image has no confirmed battery-backed RTC.  This process is
deliberately host-assisted: it waits for the PhoenixSuit ADB transport and
repairs time only after a reboot/reset or measurable clock drift.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "board_bridge"))

from gemini_adb import adb_shell  # noqa: E402

BOARD_TIME_FORMAT = "%a, %b %d %H:%M:%S %Y"


def host_stamp() -> str:
    return datetime.now().strftime("%b %d %H:%M:%S %Y")


def read_board_time() -> datetime | None:
    result = adb_shell("date", timeout=6, retries=0)
    if not result.ok:
        return None
    try:
        return datetime.strptime(result.stdout.strip(), BOARD_TIME_FORMAT)
    except ValueError:
        return None


def sync_if_needed(max_drift_seconds: int) -> str:
    board_time = read_board_time()
    now = datetime.now()
    needs_sync = board_time is None
    if board_time is not None:
        needs_sync = abs((now - board_time).total_seconds()) > max_drift_seconds
    if not needs_sync:
        return f"ok board={board_time.strftime(BOARD_TIME_FORMAT)}"

    result = adb_shell(f"date -s '{host_stamp()}'", timeout=6, retries=1)
    verified = read_board_time()
    if result.ok and verified is not None:
        return f"synced board={verified.strftime(BOARD_TIME_FORMAT)}"
    detail = result.stderr or result.stdout or "ADB unavailable"
    return f"pending {detail}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true", help="keep checking after board resets")
    parser.add_argument("--interval", type=int, default=15, help="watch interval in seconds")
    parser.add_argument("--max-drift", type=int, default=5, help="allowed clock drift before repair")
    args = parser.parse_args()

    while True:
        stamp = datetime.now().isoformat(timespec="seconds")
        print(f"[{stamp}] {sync_if_needed(args.max_drift)}", flush=True)
        if not args.watch:
            return
        time.sleep(max(2, args.interval))


if __name__ == "__main__":
    main()
