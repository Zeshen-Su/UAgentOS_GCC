from __future__ import annotations

import re
from modules.device_fabric.adapters.base import DeviceRecord, DiscoveryAdapter
from modules.device_fabric.adapters.process import run_text


class LanHotspotAdapter(DiscoveryAdapter):
    id = "lan_hotspot"

    def discover(self) -> list[DeviceRecord]:
        records: list[DeviceRecord] = []
        code, stdout, _stderr = run_text(["ip", "route"], timeout=5)
        if code != 0:
            return records

        default_match = re.search(r"default via ([0-9.]+) dev (\S+)", stdout)
        if default_match:
            gateway = default_match.group(1)
            iface = default_match.group(2)
            status = "reachable" if self._ping(gateway) else "seen"
            records.append(DeviceRecord(
                id=f"lan_gateway:{gateway}",
                name="Likely phone hotspot gateway",
                kind="phone",
                transport="wifi_hotspot",
                source=self.id,
                status=status,
                address=gateway,
                capabilities=["network_gateway", "phone_input_candidate"],
                metadata={"interface": iface, "route": stdout},
            ))

        for match in re.finditer(r"([0-9.]+/\d+) dev (\S+).*", stdout):
            cidr, iface = match.group(1), match.group(2)
            records.append(DeviceRecord(
                id=f"lan_subnet:{cidr}",
                name=f"LAN subnet {cidr}",
                kind="network",
                transport="ip",
                source=self.id,
                status="seen",
                address=cidr,
                capabilities=["network_scope"],
                metadata={"interface": iface},
            ))
        return records

    @staticmethod
    def _ping(ip: str) -> bool:
        code, _stdout, _stderr = run_text(["ping", "-c", "1", "-W", "2", ip], timeout=4)
        return code == 0
