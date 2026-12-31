from __future__ import annotations

from modules.device_fabric.adapters.base import DeviceRecord, DiscoveryAdapter
from modules.device_fabric.adapters.process import run_text


class AdbAdapter(DiscoveryAdapter):
    id = "adb"

    def discover(self) -> list[DeviceRecord]:
        code, stdout, stderr = run_text(["adb", "devices", "-l"], timeout=12)
        return self.parse_listing(code, stdout, stderr)

    def parse_listing(self, code: int, stdout: str, stderr: str) -> list[DeviceRecord]:
        """Parse an adb devices -l result, including its header."""
        records: list[DeviceRecord] = []
        if code != 0:
            records.append(DeviceRecord(
                id="adb:unavailable",
                name="ADB unavailable",
                kind="diagnostic",
                transport="adb",
                source=self.id,
                status="error",
                metadata={"stderr": stderr, "stdout": stdout},
            ))
            return records

        lines = [line.strip() for line in stdout.splitlines()[1:] if line.strip()]
        if not lines:
            records.append(DeviceRecord(
                id="adb:none",
                name="No Android device authorized over ADB",
                kind="diagnostic",
                transport="adb",
                source=self.id,
                status="missing",
                capabilities=["needs_usb_or_wireless_debugging"],
            ))
            return records

        for line in lines:
            serial = line.split()[0]
            status = line.split()[1] if len(line.split()) > 1 else "unknown"
            records.append(DeviceRecord(
                id=f"adb:{serial}",
                name=f"Android device {serial}",
                kind="phone",
                transport="adb",
                source=self.id,
                status=status,
                address=serial,
                capabilities=["phone_input", "phone.bridge", "photo.upload", "android_bridge"]
                if status == "device" else [],
                metadata={"raw": line},
            ))
        return records
