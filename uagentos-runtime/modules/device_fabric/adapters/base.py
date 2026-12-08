from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any


@dataclass
class DeviceRecord:
    id: str
    name: str
    kind: str
    transport: str
    source: str
    status: str = "unknown"
    address: str = ""
    capabilities: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    observed_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DiscoveryAdapter:
    id = "base"

    def discover(self) -> list[DeviceRecord]:
        return []
