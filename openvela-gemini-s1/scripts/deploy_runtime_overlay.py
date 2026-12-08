#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "board_bridge"))

from gemini_adb import adb_push, adb_shell  # noqa: E402


OVERLAY_FILES = [
    (ROOT / "skills" / "gemini_s1_smart_home.md", "/data/agent/skills/gemini_s1_smart_home.md"),
    (ROOT / "skills" / "smart_home.skill.md", "/data/agent/skills/smart_home.skill.md"),
    (ROOT / "config" / "tool_registry.json", "/data/agent/registry/tool_registry.json"),
    (ROOT / "config" / "uagentos_endpoint_registry.json", "/data/agent/registry/uagentos_endpoint_registry.json"),
]


def run(command: str, timeout: int = 10) -> dict:
    return adb_shell(command, timeout=timeout, retries=1).to_dict()


def push(local: Path, remote: str, timeout: int = 20) -> dict:
    return adb_push(local, remote, timeout=timeout, retries=1).to_dict()


def deploy(restart_agent: bool) -> dict:
    report: dict = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "mode": "adb_runtime_overlay",
        "target": "gemini_s1_openvela",
        "steps": [],
    }

    for command in (
        "mkdir -p /data/agent/skills",
        "mkdir -p /data/agent/registry",
        "mkdir -p /data/agent/sessions",
        "mkdir -p /data/agent/memory",
    ):
        report["steps"].append({"command": command, "result": run(command)})

    for local, remote in OVERLAY_FILES:
        report["steps"].append({"push": f"{local} -> {remote}", "result": push(local, remote)})

    if restart_agent:
        report["steps"].append({"command": "killall ai_agent", "result": run("killall ai_agent", timeout=8)})
        report["steps"].append({"command": "ai_agent --daemon &", "result": run("ai_agent --daemon &", timeout=8)})

    for command in (
        "ls /data/agent/skills",
        "ls /data/agent/registry",
        "ps",
        "ifconfig wlan0",
    ):
        report["steps"].append({"command": command, "result": run(command)})

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy Gemini-S1 OpenVela Agent runtime overlay over ADB.")
    parser.add_argument("--restart-agent", action="store_true", help="Restart ai_agent after updating skills and registries.")
    args = parser.parse_args()

    report = deploy(args.restart_agent)
    log_dir = ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "runtime_overlay_deploy.json"
    log_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"runtime_overlay_report={log_path}")


if __name__ == "__main__":
    main()
