"""Device Fabric - UAgentOS core device discovery and protocol bus.

Device Fabric is the microkernel-facing layer for "things":
phones, printers, BLE peripherals, LAN services, Home Assistant-style entities,
and future Matter/MQTT/Mi Home protocol adapters.
"""
from __future__ import annotations

import json
import os
from json import JSONDecodeError
from pathlib import Path

from kernel.tools.base import Tool
from modules.base import Module
from modules.device_fabric.adapters.adb import AdbAdapter
from modules.device_fabric.adapters.base import DeviceRecord
from modules.device_fabric.adapters.lan import LanHotspotAdapter
from modules.device_fabric.adapters.local_services import LocalServiceAdapter
from modules.device_fabric.adapters.qqbot import QQBotNotificationAdapter
from modules.device_fabric.adapters.virtual import VirtualDeviceAdapter
from modules.device_fabric.adapters.windows import (
    WindowsBleAdapter,
    WindowsBluetoothAudioAdapter,
    WindowsPnpAdapter,
    prepare_windows_audio,
)
from modules.device_fabric.capabilities import CapabilityRegistry
from modules.device_fabric.contracts import FabricAction, FabricEvent
from modules.device_fabric.policy import ActionPolicyGuard
from modules.device_fabric.practice import PracticeRecorder
from modules.device_fabric.profiles import EntityProfileRegistry
from modules.device_fabric.runtime import DeviceFabricRuntime
from modules.device_fabric.workflow import WorkflowEngine
from modules.device_fabric.event_router import EventRouter
from modules.device_fabric.link_health import LinkHealthSupervisor


class DeviceFabricModule(Module):
    @property
    def id(self) -> str:
        return "device_fabric"

    def initialize(self, kernel) -> None:
        super().initialize(kernel)
        self.project_root = Path(self.config.get("project_root", Path.cwd())).resolve()
        self.data_dir = Path(self.config.get("data_dir", "data/device_fabric"))
        if not self.data_dir.is_absolute():
            self.data_dir = self.project_root / self.data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.registry_path = self.data_dir / "devices.json"
        self.ble_seconds = int(self.config.get("ble_scan_seconds", 8))
        self.virtual_enabled = bool(self.config.get("virtual_devices", True))
        self.workflows_dir = Path(self.config.get("workflows_dir", "config/workflows"))
        if not self.workflows_dir.is_absolute():
            self.workflows_dir = self.project_root / self.workflows_dir
        self.capability_registry_path = Path(self.config.get(
            "capability_registry",
            "config/device_fabric/capability_registry.yaml",
        ))
        if not self.capability_registry_path.is_absolute():
            self.capability_registry_path = self.project_root / self.capability_registry_path
        self.capability_registry = CapabilityRegistry(self.capability_registry_path)
        self.profile_dir = Path(self.config.get("entity_profiles", "config/device_fabric/entity_profiles"))
        if not self.profile_dir.is_absolute():
            self.profile_dir = self.project_root / self.profile_dir
        self.profile_registry = EntityProfileRegistry(self.profile_dir)
        self.policy_path = Path(self.config.get("safety_policy", "config/device_fabric/safety_policy.yaml"))
        if not self.policy_path.is_absolute():
            self.policy_path = self.project_root / self.policy_path
        self.policy_guard = ActionPolicyGuard(self.policy_path)
        configured_practice_dir = self.config.get("practice_dir")
        self.practice_dir = Path(configured_practice_dir) if configured_practice_dir else self.data_dir / "practice"
        if configured_practice_dir and not self.practice_dir.is_absolute():
            self.practice_dir = self.project_root / self.practice_dir
        self.practice_recorder = PracticeRecorder(self.practice_dir)
        self.runtime = DeviceFabricRuntime(self.data_dir, self.capability_registry, self.policy_guard)
        self.workflow_engine = WorkflowEngine(self.runtime, self.workflows_dir)
        self.event_routes_path = Path(self.config.get("event_routes", "config/device_fabric/event_routes.yaml"))
        if not self.event_routes_path.is_absolute():
            self.event_routes_path = self.project_root / self.event_routes_path
        self.event_router = EventRouter(self.runtime, self.event_routes_path)
        self.link_supervisor = LinkHealthSupervisor(self.project_root, self.data_dir)
        self.qqbot_config = self.config.get("qqbot", {})
        self.runtime.register_adapter(QQBotNotificationAdapter(self.project_root, self.qqbot_config))
        self.runtime.register_adapter(LocalServiceAdapter(self.project_root, self.data_dir))
        self.runtime.register_adapter(VirtualDeviceAdapter(self.project_root, self.virtual_enabled))
        self.runtime.register_adapter(WindowsBluetoothAudioAdapter())

    def get_capability_prompt(self) -> str | None:
        return (
            "Device Fabric can discover phones, LAN gateways, Windows-visible "
            "devices, BLE advertisements, and protocol bridge candidates."
        )

    def start(self) -> None:
        super().start()
        preferred_audio = str(self.config.get("preferred_audio_endpoint") or "").strip()
        if preferred_audio:
            prepared = prepare_windows_audio(preferred_audio)
            print(f"[DeviceFabric] preferred audio prepared={prepared.get('ok')} endpoint={preferred_audio}")
        if not bool(self.config.get("link_self_check_on_start", True)):
            return
        try:
            result = self.repair_link(
                relay_host=str(self.config.get("default_relay_host", "127.0.0.1")),
                relay_port=int(self.config.get("default_relay_port", 3334)),
            )
            print(f"[DeviceFabric] endpoint link self-check healthy={result['after'].get('healthy')} actions={result.get('actions')}")
        except Exception as exc:
            print(f"[DeviceFabric] endpoint link self-check deferred: {exc}")

    def get_tools(self) -> list[Tool]:
        return [
            _DeviceFabricScanTool(self),
            _DeviceFabricListTool(self),
            _DeviceFabricRegisterTool(self),
            _DeviceFabricInvokeTool(self),
            _DeviceFabricCapabilitiesTool(self),
            _DeviceFabricProfilesTool(self),
            _DeviceFabricPolicyTool(self),
            _DeviceFabricPracticeTool(self),
            _DeviceFabricWorkflowListTool(self),
            _DeviceFabricWorkflowRunTool(self),
            _DeviceFabricEmitEventTool(self),
            _DeviceFabricLinkHealthTool(self),
            _DeviceFabricLinkRepairTool(self),
        ]

    def _adapters(self, include_ble: bool):
        adapters = [
            QQBotNotificationAdapter(self.project_root, getattr(self, "qqbot_config", {})),
            LocalServiceAdapter(self.project_root, self.data_dir),
            VirtualDeviceAdapter(self.project_root, self.virtual_enabled),
            LanHotspotAdapter(),
            AdbAdapter(),
            WindowsPnpAdapter(),
            WindowsBluetoothAudioAdapter(),
        ]
        if include_ble:
            adapters.append(WindowsBleAdapter(self.project_root, seconds=self.ble_seconds))
        return adapters

    def scan(self, include_ble: bool = True) -> dict:
        devices: list[DeviceRecord] = []
        for adapter in self._adapters(include_ble):
            try:
                devices.extend(adapter.discover())
            except Exception as exc:
                devices.append(DeviceRecord(
                    id=f"{adapter.id}:exception",
                    name=f"{adapter.id} exception",
                    kind="diagnostic",
                    transport=adapter.id,
                    source=adapter.id,
                    status="error",
                    metadata={"error": str(exc)},
                ))

        merged = self._merge(devices)
        result = {
            "devices": [d.to_dict() for d in merged],
            "summary": self._summary(merged),
        }
        self._write_json_atomic(self.registry_path, result)
        self.runtime.save_devices(merged)
        return result

    def list_devices(self) -> dict:
        if not self.registry_path.exists():
            return {"devices": [], "summary": {"message": "No scan has been run yet."}}
        try:
            return json.loads(self.registry_path.read_text(encoding="utf-8"))
        except (JSONDecodeError, OSError):
            return {"devices": [], "summary": {"message": "Device registry was temporarily unreadable; rebuilt empty view."}}

    def register_manual(self, record: dict) -> dict:
        current = self.list_devices()
        device = DeviceRecord(
            id=record["id"],
            name=record.get("name", record["id"]),
            kind=record.get("kind", "device"),
            transport=record.get("transport", "manual"),
            source="manual",
            status=record.get("status", "configured"),
            address=record.get("address", ""),
            capabilities=record.get("capabilities", []),
            metadata=record.get("metadata", {}),
        )
        devices = [DeviceRecord(**d) for d in current.get("devices", []) if d.get("id") != device.id]
        devices.append(device)
        result = {"devices": [d.to_dict() for d in devices], "summary": self._summary(devices)}
        self._write_json_atomic(self.registry_path, result)
        self.runtime.save_devices(devices)
        return result

    def invoke(self, device_id: str, capability: str, action: str, payload: dict | None = None) -> dict:
        return self.runtime.invoke(FabricAction(
            device_id=device_id,
            capability=capability,
            action=action,
            payload=payload or {},
        )).to_dict()

    def list_workflows(self) -> dict:
        return {"workflows": self.workflow_engine.list_workflows()}

    def list_capabilities(self) -> dict:
        return self.capability_registry.to_dict()

    def list_profiles(self) -> dict:
        return {
            "profiles_dir": str(self.profile_dir),
            "profiles": self.profile_registry.list_profiles(),
        }

    def get_policy(self) -> dict:
        return {
            "path": str(self.policy_path),
            "policy": self.policy_guard.raw,
        }

    def list_practice(self, limit: int = 20) -> dict:
        return {
            "practice_dir": str(self.practice_dir),
            "episodes": self.practice_recorder.list_recent(limit),
        }

    def emit_event(self, event_type: str, source: str, payload: dict | None = None) -> dict:
        if not self.registry_path.exists():
            self.scan(include_ble=False)
        event = FabricEvent(type=event_type, source=source, payload=payload or {})
        self.runtime.emit(event)
        routed = self.event_router.route(event).to_dict()
        self.practice_recorder.record_workflow("event_route", {"event": event.to_dict()}, result=routed)
        return routed

    def link_health(self, relay_host: str = "127.0.0.1", relay_port: int = 3334) -> dict:
        return self.link_supervisor.status(relay_host=relay_host, relay_port=relay_port)

    def repair_link(self, relay_host: str = "127.0.0.1", relay_port: int = 3334) -> dict:
        result = self.link_supervisor.repair(relay_host=relay_host, relay_port=relay_port)
        self.practice_recorder.record_workflow(
            "device_link_repair",
            {"relay_host": relay_host, "relay_port": relay_port},
            result=result,
        )
        return result

    def run_workflow(self, workflow_id: str, inputs: dict) -> dict:
        if not self.registry_path.exists():
            self.scan(include_ble=False)
        try:
            result = self.workflow_engine.run(workflow_id, inputs)
        except Exception as exc:
            self.practice_recorder.record_workflow(workflow_id, inputs, error=str(exc))
            raise
        result["practice"] = self.practice_recorder.record_workflow(workflow_id, inputs, result=result)
        return result

    @staticmethod
    def _merge(devices: list[DeviceRecord]) -> list[DeviceRecord]:
        seen: dict[str, DeviceRecord] = {}
        for device in devices:
            seen[device.id] = device
        return list(seen.values())

    @staticmethod
    def _summary(devices: list[DeviceRecord]) -> dict:
        return {
            "count": len(devices),
            "phones": [d.to_dict() for d in devices if d.kind == "phone"],
            "printers": [d.to_dict() for d in devices if d.kind == "printer"],
            "xiaomi_candidates": [
                d.to_dict() for d in devices
                if "xiaomi_candidate" in d.capabilities or d.kind == "xiaomi_device"
            ],
            "diagnostics": [d.to_dict() for d in devices if d.kind == "diagnostic"],
        }

    @staticmethod
    def _write_json_atomic(path: Path, payload: dict) -> None:
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)


class _DeviceFabricScanTool(Tool):
    name = "device_fabric_scan"
    description = "Scan LAN, ADB, Windows PnP, and optional BLE for phones and physical devices."
    is_read_only = True

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "include_ble": {"type": "boolean", "description": "Run active BLE scan via Windows"},
            },
        }

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(self._module.scan(bool(args.get("include_ble", True))), ensure_ascii=False, indent=2)


class _DeviceFabricListTool(Tool):
    name = "device_fabric_list"
    description = "List the latest Device Fabric registry."
    is_read_only = True

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(self._module.list_devices(), ensure_ascii=False, indent=2)


class _DeviceFabricRegisterTool(Tool):
    name = "device_fabric_register"
    description = "Manually register a device record into Device Fabric."

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "record": {"type": "object", "description": "Device record with id/name/kind/transport"},
            },
            "required": ["record"],
        }

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(self._module.register_manual(args["record"]), ensure_ascii=False, indent=2)


class _DeviceFabricInvokeTool(Tool):
    name = "device_fabric_invoke"
    description = "Invoke a capability-addressed action on a device through Device Fabric."

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "device_id": {"type": "string"},
                "capability": {"type": "string"},
                "action": {"type": "string"},
                "payload": {"type": "object"},
            },
            "required": ["device_id", "capability", "action"],
        }

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(self._module.invoke(
            args["device_id"],
            args["capability"],
            args["action"],
            args.get("payload") or {},
        ), ensure_ascii=False, indent=2)


class _DeviceFabricWorkflowListTool(Tool):
    name = "device_fabric_list_workflows"
    description = "List configured Device Fabric workflows."
    is_read_only = True

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(self._module.list_workflows(), ensure_ascii=False, indent=2)


class _DeviceFabricCapabilitiesTool(Tool):
    name = "device_fabric_capabilities"
    description = "List Device Fabric capability namespaces, actions, aliases, and schemas."
    is_read_only = True

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(self._module.list_capabilities(), ensure_ascii=False, indent=2)


class _DeviceFabricProfilesTool(Tool):
    name = "device_fabric_profiles"
    description = "List protocol-neutral Entity Profiles for connectable things."
    is_read_only = True

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(self._module.list_profiles(), ensure_ascii=False, indent=2)


class _DeviceFabricPolicyTool(Tool):
    name = "device_fabric_policy"
    description = "Show the generic Device Fabric action safety policy."
    is_read_only = True

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(self._module.get_policy(), ensure_ascii=False, indent=2)


class _DeviceFabricPracticeTool(Tool):
    name = "device_fabric_practice"
    description = "List recent Device Fabric execution episodes."
    is_read_only = True

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 20},
            },
        }

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(self._module.list_practice(int(args.get("limit", 20))), ensure_ascii=False, indent=2)


class _DeviceFabricWorkflowRunTool(Tool):
    name = "device_fabric_run_workflow"
    description = "Run a capability-bound workflow, such as phone photo to enhanced print."

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "workflow_id": {"type": "string"},
                "inputs": {"type": "object"},
            },
            "required": ["workflow_id", "inputs"],
        }

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(
            self._module.run_workflow(args["workflow_id"], args.get("inputs") or {}),
            ensure_ascii=False,
            indent=2,
        )


class _DeviceFabricEmitEventTool(Tool):
    name = "device_fabric_emit_event"
    description = "Emit a protocol-neutral physical-world event and route it to capability-addressed actions."

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "event_type": {"type": "string"},
                "source": {"type": "string"},
                "payload": {"type": "object"},
            },
            "required": ["event_type", "source"],
        }

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(
            self._module.emit_event(args["event_type"], args["source"], args.get("payload") or {}),
            ensure_ascii=False,
            indent=2,
        )


class _DeviceFabricLinkHealthTool(Tool):
    name = "device_fabric_link_health"
    description = "Check UAgentOS-managed endpoint link health without broad OS scans."
    is_read_only = True

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relay_host": {"type": "string", "default": "127.0.0.1"},
                "relay_port": {"type": "integer", "default": 3334},
            },
        }

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(
            self._module.link_health(
                relay_host=args.get("relay_host") or "127.0.0.1",
                relay_port=int(args.get("relay_port", 3334)),
            ),
            ensure_ascii=False,
            indent=2,
        )


class _DeviceFabricLinkRepairTool(Tool):
    name = "device_fabric_link_repair"
    description = "Repair UAgentOS-managed endpoint links with bounded service/relay actions."

    def __init__(self, module: DeviceFabricModule):
        self._module = module

    @property
    def tool_type(self) -> str:
        return "module"

    @property
    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relay_host": {"type": "string", "default": "127.0.0.1"},
                "relay_port": {"type": "integer", "default": 3334},
            },
        }

    async def call(self, *, args: dict, context: dict | None = None) -> str:
        return json.dumps(
            self._module.repair_link(
                relay_host=args.get("relay_host") or "127.0.0.1",
                relay_port=int(args.get("relay_port", 3334)),
            ),
            ensure_ascii=False,
            indent=2,
        )
