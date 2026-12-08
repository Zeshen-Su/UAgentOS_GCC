#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "board_bridge"))

from gemini_adb import adb_shell  # noqa: E402


LOG_DIR = ROOT / "logs"
REPORT_PATH = LOG_DIR / "gemini_s1_post_flash_smoke.json"

WIFI_RECONNECT_COMMANDS = [
    "wapi mode wlan0 2",
    "wapi reconnect wlan0",
    "sleep 8",
    "renew wlan0",
]

SERVICE_START_COMMANDS = [
    "bluetoothd &",
    "ai_agent --daemon &",
]

PROBE_COMMANDS = {
    "system": [
        "uname -a",
        "date",
        "free",
        "ps",
        "help",
    ],
    "display_and_sensors": [
        "ps",
        "ls /dev/sensor",
        "cat /dev/sensor/temp0",
        "cat /dev/sensor/humi0",
        "cat /dev/sensor/light0",
        "cat /dev/sensor/prox0",
    ],
    "network": [
        "cat /data/etc/wifi/wapi.conf",
        "wapi show wlan0",
        "ifconfig wlan0",
        "netstat",
    ],
    "agent": [
        "ls /data/agent",
        "ai_agent --help",
        "netstat",
    ],
    "bluetooth": [
        "bttool state",
        "bttool get name",
        "bttool get bonded 1",
        "bttool get connected 1",
        "bttool a2dpsrc",
    ],
}


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def run(command: str, timeout: int = 10) -> dict:
    return adb_shell(command, timeout=timeout, retries=1).to_dict()


def extract_ipv4(ifconfig_output: str) -> str | None:
    for token in ifconfig_output.replace("\n", " ").split():
        if token.startswith("addr:"):
            value = token.split(":", 1)[1]
            if value and value != "0.0.0.0":
                return value
    return None


def tcp_probe(host: str, port: int, timeout: float = 1.5) -> dict:
    started = time.time()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return {"ok": True, "host": host, "port": port, "latency_ms": int((time.time() - started) * 1000)}
    except OSError as exc:
        return {"ok": False, "host": host, "port": port, "reason": str(exc)}


def maybe_repair_services(report: dict) -> list[dict]:
    actions: list[dict] = []
    ps_text = report["groups"].get("system", {}).get("ps", {}).get("stdout", "")
    if "bluetoothd" not in ps_text:
        actions.append({"command": SERVICE_START_COMMANDS[0], "result": run(SERVICE_START_COMMANDS[0], timeout=6)})
    if "ai_agent" not in ps_text:
        actions.append({"command": SERVICE_START_COMMANDS[1], "result": run(SERVICE_START_COMMANDS[1], timeout=6)})
    return actions


def maybe_repair_wifi(report: dict) -> list[dict]:
    actions: list[dict] = []
    ifconfig_text = report["groups"].get("network", {}).get("ifconfig wlan0", {}).get("stdout", "")
    if extract_ipv4(ifconfig_text):
        return actions
    for command in WIFI_RECONNECT_COMMANDS:
        actions.append({"command": command, "result": run(command, timeout=12)})
    actions.append({"command": "ifconfig wlan0", "result": run("ifconfig wlan0", timeout=8)})
    return actions


def build_report(repair: bool) -> dict:
    report: dict = {
        "time": now(),
        "target": "gemini_s1_openvela_agent",
        "repair_requested": repair,
        "groups": {},
        "repairs": {},
        "summary": {},
    }

    for group, commands in PROBE_COMMANDS.items():
        report["groups"][group] = {}
        for command in commands:
            report["groups"][group][command] = run(command, timeout=12)

    if repair:
        report["repairs"]["services"] = maybe_repair_services(report)
        report["repairs"]["wifi"] = maybe_repair_wifi(report)
        for command in ("ps", "ifconfig wlan0", "netstat", "bttool a2dpsrc"):
            report["groups"].setdefault("after_repair", {})[command] = run(command, timeout=12)

    network_group = report["groups"].get("after_repair", report["groups"].get("network", {}))
    ifconfig_text = network_group.get("ifconfig wlan0", {}).get("stdout", "")
    board_ip = extract_ipv4(ifconfig_text)
    report["summary"]["board_ip"] = board_ip
    if board_ip:
        report["summary"]["agent_ws_28789"] = tcp_probe(board_ip, 28789)

    ps_group = report["groups"].get("after_repair", report["groups"].get("system", {}))
    ps_text = ps_group.get("ps", {}).get("stdout", "")
    report["summary"]["luncher_mini_running"] = "luncher_mini" in ps_text
    report["summary"]["ai_agent_running"] = "ai_agent" in ps_text
    report["summary"]["bluetoothd_running"] = "bluetoothd" in ps_text

    help_text = report["groups"].get("system", {}).get("help", {}).get("stdout", "")
    a2dp_text = (
        report["groups"].get("after_repair", {}).get("bttool a2dpsrc", {}).get("stdout")
        or report["groups"].get("bluetooth", {}).get("bttool a2dpsrc", {}).get("stdout", "")
    )
    report["summary"]["ai_agent_builtin_visible"] = "ai_agent" in help_text
    report["summary"]["a2dp_source_command_visible"] = "a2dp" in a2dp_text.lower() or "source" in a2dp_text.lower()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Gemini-S1 post-flash OpenVela Agent smoke test.")
    parser.add_argument("--repair", action="store_true", help="Try non-destructive runtime repairs for WiFi and daemon processes.")
    args = parser.parse_args()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    report = build_report(args.repair)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"full_report={REPORT_PATH}")


if __name__ == "__main__":
    main()
