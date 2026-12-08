from __future__ import annotations

from dataclasses import asdict, dataclass, field
from concurrent.futures import ThreadPoolExecutor
import time
from pathlib import Path
from typing import Any

import yaml

from modules.device_fabric.contracts import ActionResult, FabricAction, FabricEvent
from modules.device_fabric.runtime import DeviceFabricRuntime


SEVERITY_RANK = {
    "debug": 0,
    "info": 1,
    "notice": 2,
    "warning": 3,
    "warn": 3,
    "alert": 4,
    "critical": 5,
    "emergency": 6,
}


@dataclass
class RoutedAction:
    route_id: str
    role: str
    device_id: str
    capability: str
    action: str
    result: dict[str, Any]


@dataclass
class RouteEvaluation:
    event: dict[str, Any]
    matched_routes: list[str] = field(default_factory=list)
    actions: list[RoutedAction] = field(default_factory=list)
    ignored_routes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "matched_routes": self.matched_routes,
            "actions": [asdict(action) for action in self.actions],
            "ignored_routes": self.ignored_routes,
        }


class EventRouter:
    """Route physical-world events to capability-addressed actions.

    The router intentionally knows nothing about Huawei phones, embedded boards,
    QQ, Mi Home, or any specific endpoint. It sees events, roles, capabilities,
    and policy-bounded actions.
    """

    def __init__(self, runtime: DeviceFabricRuntime, routes_path: Path):
        self.runtime = runtime
        self.routes_path = routes_path
        self.raw: dict[str, Any] = {}
        self._last_action_at: dict[str, float] = {}
        self.load()

    def load(self) -> None:
        if not self.routes_path.exists():
            self.raw = {"routes": []}
            return
        self.raw = yaml.safe_load(self.routes_path.read_text(encoding="utf-8")) or {"routes": []}

    def route(self, event: FabricEvent) -> RouteEvaluation:
        self.load()
        evaluation = RouteEvaluation(event=event.to_dict())
        for route in self.raw.get("routes", []) or []:
            route_id = str(route.get("id", "unnamed_route"))
            if not self._matches(event, route.get("match", {}) or {}):
                evaluation.ignored_routes.append(route_id)
                continue
            evaluation.matched_routes.append(route_id)
            action_specs = route.get("actions", []) or []
            if len(action_specs) <= 1:
                for action_spec in action_specs:
                    evaluation.actions.append(self._invoke_action(route_id, event, action_spec))
                continue

            # Independent capability endpoints are a fan-out.  A slow network
            # notifier must not postpone an audio, display, actuator, or future
            # endpoint subscribed to the same semantic event.
            with ThreadPoolExecutor(max_workers=min(len(action_specs), 8),
                                    thread_name_prefix="fabric-route") as pool:
                futures = [
                    pool.submit(self._invoke_action, route_id, event, action_spec)
                    for action_spec in action_specs
                ]
                evaluation.actions.extend(future.result() for future in futures)
        return evaluation

    def _invoke_action(self, route_id: str, event: FabricEvent, action_spec: dict[str, Any]) -> RoutedAction:
        role = str(action_spec.get("role", ""))
        capability = str(action_spec.get("capability", ""))
        action_name = str(action_spec.get("action", ""))
        explicit_device = str(action_spec.get("device_id", ""))
        cooldown = float(action_spec.get("cooldown_seconds", 0) or 0)
        cooldown_key = str(action_spec.get("cooldown_key") or f"{route_id}:{explicit_device or role}:{capability}:{action_name}")
        if cooldown > 0:
            elapsed = time.monotonic() - self._last_action_at.get(cooldown_key, 0.0)
            if elapsed < cooldown:
                result = ActionResult(
                    True,
                    explicit_device,
                    capability,
                    action_name,
                    "cooldown",
                    {"cooldown_seconds": cooldown, "elapsed_seconds": round(elapsed, 3)},
                )
                return RoutedAction(route_id, role, explicit_device, capability, action_name, result.to_dict())
        payload = self._resolve(action_spec.get("payload", {}) or {}, event)
        devices = self._select_devices(role, capability, explicit_device)
        if not devices:
            result = ActionResult(False, "", capability, action_name, "no_route_target", error=f"No device satisfies role={role!r} capability={capability!r}")
            return RoutedAction(route_id, role, "", capability, action_name, result.to_dict())

        attempts: list[dict[str, Any]] = []
        last_result: ActionResult | None = None
        last_device_id = ""
        for device in devices:
            result = self.runtime.invoke(FabricAction(
                device_id=device.id,
                capability=capability,
                action=action_name,
                payload=payload,
                trace_id=str(event.payload.get("trace_id", "")),
            ))
            last_result = result
            last_device_id = device.id
            attempts.append({
                "device_id": device.id,
                "ok": result.ok,
                "status": result.status,
                "error": result.error,
            })
            if result.ok:
                if cooldown > 0:
                    self._last_action_at[cooldown_key] = time.monotonic()
                result_dict = result.to_dict()
                if len(attempts) > 1:
                    result_dict.setdefault("payload", {})["attempts"] = attempts
                return RoutedAction(route_id, role, device.id, capability, action_name, result_dict)

        result_dict = (last_result or ActionResult(False, "", capability, action_name, "failed")).to_dict()
        result_dict.setdefault("payload", {})["attempts"] = attempts
        return RoutedAction(route_id, role, last_device_id, capability, action_name, result_dict)

    def _select_devices(self, role: str, capability: str, explicit: str = ""):
        self.runtime.load_devices()
        if explicit:
            device = self.runtime.devices.get(explicit)
            return [device] if device else []
        matches = self.runtime.find_by_role(role, [capability] if capability else [])
        if matches:
            return self._rank_devices(matches)
        if capability:
            capable = [device for device in self.runtime.devices.values() if capability in device.capabilities]
            if capable:
                return self._rank_devices(capable)
        return []

    @staticmethod
    def _rank_devices(devices):
        return sorted(
            devices,
            key=lambda device: (
                1 if str(device.status).lower() in {"online", "configured", "reachable"} else 0,
                int(device.metadata.get("priority", 0) or 0),
                device.id,
            ),
            reverse=True,
        )

    def _matches(self, event: FabricEvent, match: dict[str, Any]) -> bool:
        event_types = match.get("event_types") or []
        if event_types and event.type not in event_types:
            return False
        sources = match.get("sources") or []
        if sources and event.source not in sources:
            return False
        min_severity = match.get("severity_at_least") or match.get("min_severity")
        if min_severity and self._severity(event) < SEVERITY_RANK.get(str(min_severity).lower(), 0):
            return False
        for key in match.get("payload_has") or []:
            if self._lookup(event.payload, str(key), missing=None) is None:
                return False
        for key, expected in (match.get("payload_equals") or {}).items():
            if self._lookup(event.payload, str(key), missing=None) != expected:
                return False
        for key, expected in (match.get("payload_not_equals") or {}).items():
            if self._lookup(event.payload, str(key), missing=None) == expected:
                return False
        for key, raw_minimum in (match.get("payload_min") or {}).items():
            try:
                value = float(self._lookup(event.payload, str(key), missing=0) or 0)
                minimum = float(raw_minimum)
            except (TypeError, ValueError):
                return False
            if value < minimum:
                return False
        return True

    @staticmethod
    def _severity(event: FabricEvent) -> int:
        raw = event.payload.get("severity") or event.payload.get("level") or "info"
        return SEVERITY_RANK.get(str(raw).lower(), 1)

    def _resolve(self, value: Any, event: FabricEvent) -> Any:
        if isinstance(value, dict):
            if "message_template" in value:
                resolved = {k: self._resolve(v, event) for k, v in value.items() if k != "message_template"}
                resolved["message"] = self._format_template(str(value["message_template"]), event)
                return resolved
            return {k: self._resolve(v, event) for k, v in value.items()}
        if isinstance(value, list):
            return [self._resolve(item, event) for item in value]
        if isinstance(value, str) and value.startswith("$event."):
            return self._lookup_event(event, value[len("$event."):])
        return value

    def _lookup_event(self, event: FabricEvent, path: str) -> Any:
        if path == "type":
            return event.type
        if path == "source":
            return event.source
        if path == "observed_at":
            return event.observed_at
        if path.startswith("payload."):
            return self._lookup(event.payload, path[len("payload."):], missing="")
        return ""

    @staticmethod
    def _lookup(payload: dict[str, Any], path: str, missing: Any = "") -> Any:
        current: Any = payload
        for part in path.split("."):
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                return missing
        return current

    def _format_template(self, template: str, event: FabricEvent) -> str:
        values = {
            "type": event.type,
            "source": event.source,
            "severity": str(event.payload.get("severity") or event.payload.get("level") or "info"),
            "summary": str(event.payload.get("summary") or event.payload.get("message") or ""),
            "observed_at": event.observed_at,
        }
        try:
            return template.format(**values)
        except Exception:
            return template
