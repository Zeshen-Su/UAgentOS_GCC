from __future__ import annotations

import json
import os
from json import JSONDecodeError
from pathlib import Path
from typing import Any

from modules.device_fabric.adapters.base import DeviceRecord
from modules.device_fabric.capabilities import CapabilityRegistry
from modules.device_fabric.contracts import ActionResult, FabricAction, FabricEvent, ProtocolAdapter, now_iso
from modules.device_fabric.policy import ActionPolicyGuard


class DeviceFabricRuntime:
    """Runtime registry and dispatch bus for physical and virtual devices."""

    def __init__(
        self,
        data_dir: Path,
        capability_registry: CapabilityRegistry | None = None,
        policy_guard: ActionPolicyGuard | None = None,
    ):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.devices_path = self.data_dir / "runtime_devices.json"
        self.events_path = self.data_dir / "events.jsonl"
        self.actions_path = self.data_dir / "actions.jsonl"
        self.adapters: list[ProtocolAdapter] = []
        self.devices: dict[str, DeviceRecord] = {}
        self.capability_registry = capability_registry
        self.policy_guard = policy_guard

    def register_adapter(self, adapter: ProtocolAdapter) -> None:
        self.adapters.append(adapter)

    def load_devices(self) -> dict[str, DeviceRecord]:
        if not self.devices_path.exists():
            self.devices = {}
            return self.devices
        try:
            raw = json.loads(self.devices_path.read_text(encoding="utf-8"))
        except (JSONDecodeError, OSError):
            self.devices = {}
            return self.devices
        records = raw.get("devices", raw if isinstance(raw, list) else [])
        self.devices = {item["id"]: DeviceRecord(**item) for item in records}
        return self.devices

    def save_devices(self, devices: list[DeviceRecord] | None = None) -> dict[str, Any]:
        if devices is not None:
            self.devices = {device.id: device for device in devices}
        payload = {
            "devices": [device.to_dict() for device in self.devices.values()],
            "updated_at": now_iso(),
        }
        tmp = self.devices_path.with_name(f"{self.devices_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.devices_path)
        return payload

    def upsert(self, record: DeviceRecord) -> DeviceRecord:
        self.load_devices()
        self.devices[record.id] = record
        self.save_devices()
        return record

    def find_by_role(self, role: str, capabilities: list[str] | None = None) -> list[DeviceRecord]:
        self.load_devices()
        required = set(capabilities or [])
        matches = []
        for device in self.devices.values():
            roles = set(device.metadata.get("roles", []))
            caps = set(device.capabilities)
            if role and role not in roles and role != device.kind:
                continue
            if required and not required.issubset(caps):
                continue
            matches.append(device)
        return matches

    def invoke(self, action: FabricAction) -> ActionResult:
        self.load_devices()
        self._append_jsonl(self.actions_path, {
            "type": "action.requested",
            "action": action.__dict__,
            "observed_at": now_iso(),
        })
        policy = self._evaluate_policy(action)
        if policy and not policy.allowed:
            result = ActionResult(
                ok=False,
                device_id=action.device_id,
                capability=action.capability,
                action=action.action,
                status="blocked_by_policy",
                payload={"policy": policy.to_dict()},
                error=policy.reason,
            )
            self._append_jsonl(self.actions_path, {
                "type": "action.blocked",
                "result": result.to_dict(),
                "observed_at": now_iso(),
            })
            return result

        for adapter in self.adapters:
            if not adapter.can_invoke(action):
                continue
            target = self.devices.get(action.device_id)
            enriched_action = action
            if target:
                enriched_payload = dict(action.payload)
                enriched_payload.setdefault("_target_device", target.to_dict())
                enriched_action = FabricAction(
                    device_id=action.device_id,
                    capability=action.capability,
                    action=action.action,
                    payload=enriched_payload,
                    trace_id=action.trace_id,
                )
            result = adapter.invoke(enriched_action)
            self._append_jsonl(self.actions_path, {
                "type": "action.completed",
                "result": result.to_dict(),
                "observed_at": now_iso(),
            })
            return result
        result = ActionResult(
            ok=False,
            device_id=action.device_id,
            capability=action.capability,
            action=action.action,
            status="no_adapter",
            error="No registered adapter accepted this capability action.",
        )
        self._append_jsonl(self.actions_path, {
            "type": "action.failed",
            "result": result.to_dict(),
            "observed_at": now_iso(),
        })
        return result

    def emit(self, event: FabricEvent) -> None:
        self._append_jsonl(self.events_path, event.to_dict())

    def _evaluate_policy(self, action: FabricAction):
        if not self.policy_guard:
            return None
        known_device = action.device_id in self.devices
        known_capability = True
        policy_action = action
        if self.capability_registry:
            known_capability = self.capability_registry.has(action.capability)
            canonical = self.capability_registry.canonical(action.capability)
            policy_action = FabricAction(
                device_id=action.device_id,
                capability=canonical,
                action=action.action,
                payload=action.payload,
                trace_id=action.trace_id,
            )
        return self.policy_guard.evaluate(policy_action, known_capability=known_capability, known_device=known_device)

    @staticmethod
    def _append_jsonl(path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
