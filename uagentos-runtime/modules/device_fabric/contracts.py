from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass
class TransportEndpoint:
    """A protocol-level way to reach a device or service."""

    transport: str
    address: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DeviceCapability:
    """A normalized capability exposed by a device adapter."""

    name: str
    actions: list[str] = field(default_factory=list)
    schema: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FabricEvent:
    """An event emitted by an adapter, workflow, or physical device."""

    type: str
    source: str
    payload: dict[str, Any] = field(default_factory=dict)
    observed_at: str = field(default_factory=now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FabricAction:
    """Capability-addressed action request.

    The caller targets a capability/action pair, not an implementation detail
    such as Mi Home, BLE, RFCOMM, ADB, MQTT, or Home Assistant.
    """

    device_id: str
    capability: str
    action: str
    payload: dict[str, Any] = field(default_factory=dict)
    trace_id: str = ""


@dataclass
class ActionResult:
    ok: bool
    device_id: str
    capability: str
    action: str
    status: str
    payload: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    observed_at: str = field(default_factory=now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ProtocolAdapter:
    """Protocol adapter boundary for UAgentOS device networking.

    Adapters can wrap LAN HTTP, BLE, Classic Bluetooth, HDC/ADB, MQTT, Matter,
    Home Assistant, desktop automation, or a phone-side app. The microkernel
    only depends on this contract.
    """

    id = "base"

    def discover(self) -> list:
        return []

    def can_invoke(self, action: FabricAction) -> bool:
        return False

    def invoke(self, action: FabricAction) -> ActionResult:
        return ActionResult(
            ok=False,
            device_id=action.device_id,
            capability=action.capability,
            action=action.action,
            status="unsupported",
            error=f"{self.id} cannot invoke {action.capability}.{action.action}",
        )
