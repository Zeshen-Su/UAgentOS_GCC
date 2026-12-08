#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "board_bridge"))

from gemini_adb import adb_shell  # noqa: E402


CAPABILITY_COMMANDS = {
    "system": [
        "help",
        "uname -a",
        "ps",
        "free",
        "mount",
        "ls /",
        "ls /bin",
        "ls /data",
        "ls /data/local",
    ],
    "sensors": [
        "ls /dev",
        "ls /dev/sensor",
        "cat /dev/sensor/temp0",
        "cat /dev/sensor/humi0",
        "cat /dev/sensor/light0",
        "cat /dev/sensor/prox0",
    ],
    "network": [
        "ifconfig",
        "wapi scan wlan0",
        "netstat",
        "ping -c 1 192.168.3.1",
    ],
    "interpreters": [
        "quickjs -h",
        "qjs -h",
        "lua -v",
        "iwasm --version",
        "wasm3 --version",
        "toywasm --version",
    ],
    "transfer_and_exec": [
        "pwd",
        "echo openvela_agent_probe",
        "chmod 755 /data/local/ov_agent_service",
        "/data/local/ov_agent_service \"查询设备端点\"",
    ],
}


def run_probe() -> dict:
    out: dict[str, object] = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "target": "gemini_s1_openvela",
        "groups": {},
    }
    for group, commands in CAPABILITY_COMMANDS.items():
        group_out = {}
        for command in commands:
            group_out[command] = adb_shell(command, timeout=8, retries=1).to_dict()
        out["groups"][group] = group_out
    return out


def main() -> None:
    result = run_probe()
    log_dir = ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "runtime_capability_probe.json"
    log_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
