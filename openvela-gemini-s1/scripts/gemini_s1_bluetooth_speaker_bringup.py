#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "board_bridge"))

from gemini_adb import adb_shell  # noqa: E402


LOG_PATH = ROOT / "logs" / "gemini_s1_bluetooth_speaker_bringup.json"
ADDR_RE = re.compile(r"(?i)([0-9a-f]{2}(?::[0-9a-f]{2}){5})")


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def run(command: str, timeout: int = 12) -> dict:
    return adb_shell(command, timeout=timeout, retries=1).to_dict()


def find_addresses(text: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for match in ADDR_RE.finditer(text):
        addr = match.group(1).upper()
        if addr not in seen:
            seen.add(addr)
            out.append(addr)
    return out


def command_sequence(addr: str | None, inquiry_seconds: int,
                     speak_text: str, skip_inquiry: bool) -> dict:
    report: dict = {
        "time": now(),
        "target": "gemini_s1_openvela_bluetooth_audio",
        "requested_addr": addr,
        "steps": [],
        "summary": {},
    }

    preflight = [
        "bluetoothd &",
        "ai_agent --daemon &",
        "bttool enable",
        "bttool state",
        "bttool get name",
        "bttool get bonded 1",
        "bttool get connected 1",
        "bttool a2dpsrc",
    ]
    for command in preflight:
        report["steps"].append({"command": command, "result": run(command, timeout=10)})

    discovered: list[str] = []
    if not skip_inquiry:
        inquiry_cmd = f"bttool inquiry start {inquiry_seconds} 0"
        inquiry = run(inquiry_cmd, timeout=max(16, inquiry_seconds * 2))
        report["steps"].append({"command": inquiry_cmd, "result": inquiry})
        report["steps"].append({"command": "bttool inquiry stop", "result": run("bttool inquiry stop", timeout=8)})
        discovered = find_addresses(inquiry.get("stdout", "") + "\n" + inquiry.get("stderr", ""))
    report["summary"]["discovered_addresses"] = discovered

    if not addr:
        report["summary"]["next_action"] = "Choose the Xiaomi speaker address from discovered_addresses, then rerun with --addr XX:XX:XX:XX:XX:XX."
        return report

    connect_steps = [
        f"bttool device {addr}",
        f"bttool createbond {addr} 1",
        f"bttool connect {addr}",
        f"bttool a2dpsrc connect {addr}",
        f"bttool a2dpsrc state {addr}",
        f"bttool device {addr}",
    ]
    for command in connect_steps:
        result = run(command, timeout=18)
        report["steps"].append({"command": command, "result": result})
        time.sleep(0.5)

    audio_tests = [
        "net_status",
        "set_voice_tts volc",
        "set_volc_speaker zh_female_cancan",
        f"speak {speak_text}",
        (
            "ask 请调用 gemini_audio_speak，endpoint 选择 audio:xiaomi_speaker，"
            f"播报这句话：{speak_text}"
        ),
    ]
    for command in audio_tests:
        result = run(command, timeout=55)
        report["steps"].append({"command": command, "result": result})
        time.sleep(0.5)

    joined = "\n".join(
        str(step["result"].get("stdout", "")) + "\n" + str(step["result"].get("stderr", ""))
        for step in report["steps"]
    ).lower()
    report["summary"]["a2dp_connect_attempted"] = True
    report["summary"]["looks_connected"] = "connected" in joined or "connect success" in joined or "state" in joined
    report["summary"]["agent_audio_test_requested"] = speak_text
    report["summary"]["agent_audio_test_observable"] = "Listen for the Xiaomi speaker. If silent, inspect the last ask/voice logs in this report."
    report["summary"]["next_action"] = "If connected but silent, debug TTS credentials or playback route; if not connected, fix Bluetooth pairing first."
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Bring up Gemini-S1 Bluetooth A2DP Source against a room speaker.")
    parser.add_argument("--addr", help="Classic Bluetooth address of the speaker, e.g. 50:FE:39:39:C7:CE.")
    parser.add_argument("--inquiry-seconds", type=int, default=12)
    parser.add_argument("--skip-inquiry", action="store_true", help="Skip Bluetooth inquiry when the target address is already known.")
    parser.add_argument("--speak-text", default="Gemini S1 板端智能体音箱链路测试。", help="Text the board Agent should speak after A2DP connect.")
    args = parser.parse_args()

    report = command_sequence(args.addr, args.inquiry_seconds, args.speak_text, args.skip_inquiry)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOG_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"full_report={LOG_PATH}")


if __name__ == "__main__":
    main()
