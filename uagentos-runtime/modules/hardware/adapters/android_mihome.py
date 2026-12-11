from __future__ import annotations

import os
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path


class AndroidMiHomeAdapter:
    """Push an image to the phone and drive Xiaomi Home's print entry.

    This is the operational bridge while the raw Xiaomi printer protocol is
    being captured. This experimental route sends ADB commands and taps configured UI labels.
    UI interaction does not verify physical printing; app versions may differ.
    """

    DEFAULT_PACKAGES = (
        "com.xiaomi.smarthome",
        "com.xiaomi.mihome",
    )

    DEFAULT_LABELS = (
        "打印照片",
        "照片打印",
        "打印",
        "开始打印",
        "确定",
        "下一步",
        "Print photos",
        "Print",
        "Start print",
        "OK",
    )

    def __init__(
        self,
        serial: str | None = None,
        package: str | None = None,
        remote_dir: str | None = None,
        labels: list[str] | None = None,
    ) -> None:
        self.serial = serial or os.getenv("PHOTO_BUTLER_ADB_SERIAL", "")
        self.package = package or os.getenv("PHOTO_BUTLER_MIHOME_PACKAGE", "")
        self.remote_dir = remote_dir or os.getenv(
            "PHOTO_BUTLER_PHONE_DROP_DIR",
            "/sdcard/Download/UAgentOS/photo_print_butler",
        )
        label_env = os.getenv("PHOTO_BUTLER_MIHOME_LABELS", "")
        self.labels = labels or [x.strip() for x in label_env.split(",") if x.strip()] or list(self.DEFAULT_LABELS)

    def print_image(self, image_path: Path) -> dict:
        device = self._select_device()
        package = self.package or self._find_mihome_package(device)
        if not package:
            raise RuntimeError("ADB is connected, but Xiaomi Home/Mi Home package was not found on the phone.")

        remote_path = f"{self.remote_dir.rstrip('/')}/{image_path.name}"
        self._adb(["shell", "mkdir", "-p", self.remote_dir], device)
        self._adb(["push", str(image_path), remote_path], device)
        self._adb([
            "shell",
            "am",
            "broadcast",
            "-a",
            "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
            "-d",
            f"file://{remote_path}",
        ], device, check=False)
        time.sleep(1.0)

        launch_attempts = self._launch_share_intent(device, package, remote_path)
        clicks = self._drive_print_buttons(device)
        return {
            "mode": "android_mihome",
            "status": "interaction_attempted",
            "adb_serial": device,
            "package": package,
            "remote_path": remote_path,
            "launch_attempts": launch_attempts,
            "automation_clicks": clicks,
            "note": "If the printer asks for confirmation on the phone, add the visible label to PHOTO_BUTLER_MIHOME_LABELS.",
        }

    def probe(self) -> dict:
        try:
            devices = self._adb_devices()
        except Exception as exc:
            return {"ok": False, "error": str(exc), "devices": [], "packages": {}}
        packages = {}
        for device in devices:
            try:
                packages[device] = self._installed_packages(device)
            except Exception as exc:
                packages[device] = {"error": str(exc)}
        return {"ok": True, "devices": devices, "packages": packages}

    def _select_device(self) -> str:
        devices = self._adb_devices()
        if self.serial:
            if self.serial not in devices:
                raise RuntimeError(f"ADB device {self.serial} is not connected/authorized. Connected: {devices}")
            return self.serial
        if not devices:
            raise RuntimeError("No authorized ADB device. Enable USB or wireless debugging on the selected Android phone.")
        if len(devices) > 1:
            raise RuntimeError(f"Multiple ADB devices found; set PHOTO_BUTLER_ADB_SERIAL. Connected: {devices}")
        return devices[0]

    def _adb_devices(self) -> list[str]:
        proc = self._run(["adb", "devices"], check=True)
        devices = []
        for line in proc.stdout.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                devices.append(parts[0])
        return devices

    def _installed_packages(self, device: str) -> list[str]:
        proc = self._adb(["shell", "pm", "list", "packages"], device)
        return [line.split(":", 1)[1].strip() for line in proc.stdout.splitlines() if line.startswith("package:")]

    def _find_mihome_package(self, device: str) -> str:
        packages = set(self._installed_packages(device))
        for package in self.DEFAULT_PACKAGES:
            if package in packages:
                return package
        for package in sorted(packages):
            if "xiaomi" in package.lower() and ("home" in package.lower() or "smarthome" in package.lower()):
                return package
        return ""

    def _launch_share_intent(self, device: str, package: str, remote_path: str) -> list[dict]:
        attempts = []
        targets = [
            ["--eu", "android.intent.extra.STREAM", f"file://{remote_path}"],
            ["-d", f"file://{remote_path}"],
        ]
        for extra in targets:
            args = [
                "shell",
                "am",
                "start",
                "-a",
                "android.intent.action.SEND",
                "-t",
                "image/jpeg",
                "--grant-read-uri-permission",
                *extra,
                "-p",
                package,
            ]
            proc = self._adb(args, device, check=False)
            attempts.append({"args": args, "returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr})
            time.sleep(2.0)
            if proc.returncode == 0 and "Error" not in proc.stdout + proc.stderr:
                break
        return attempts

    def _drive_print_buttons(self, device: str, rounds: int = 10) -> list[dict]:
        clicks = []
        for _ in range(rounds):
            dump = self._dump_ui(device)
            if not dump:
                break
            clicked = False
            for label in self.labels:
                bounds = self._find_label_bounds(dump, label)
                if not bounds:
                    continue
                x = (bounds[0] + bounds[2]) // 2
                y = (bounds[1] + bounds[3]) // 2
                self._adb(["shell", "input", "tap", str(x), str(y)], device, check=False)
                clicks.append({"label": label, "x": x, "y": y})
                clicked = True
                time.sleep(1.5)
                break
            if not clicked:
                break
        return clicks

    def _dump_ui(self, device: str) -> str:
        self._adb(["shell", "uiautomator", "dump", "/sdcard/window.xml"], device, check=False)
        proc = self._adb(["exec-out", "cat", "/sdcard/window.xml"], device, check=False)
        return proc.stdout

    @staticmethod
    def _find_label_bounds(xml_text: str, label: str) -> tuple[int, int, int, int] | None:
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return None
        for node in root.iter():
            text = (node.attrib.get("text") or "") + " " + (node.attrib.get("content-desc") or "")
            if label not in text:
                continue
            bounds = node.attrib.get("bounds", "")
            match = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds)
            if match:
                return tuple(int(x) for x in match.groups())
        return None

    def _adb(self, args: list[str], device: str, check: bool = True) -> subprocess.CompletedProcess:
        cmd = ["adb", "-s", device, *args]
        return self._run(cmd, check=check)

    @staticmethod
    def _run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)
        if check and proc.returncode != 0:
            raise RuntimeError(f"Command failed: {' '.join(cmd)}\n{proc.stderr or proc.stdout}")
        return proc
