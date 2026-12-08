from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from modules.device_fabric.contracts import FabricAction
from modules.device_fabric.runtime import DeviceFabricRuntime


class WorkflowError(RuntimeError):
    pass


class WorkflowEngine:
    """Small capability-based workflow runner.

    Workflows bind roles to capabilities. A story can say "processor needs
    image.enhance" and "printer needs printer.print_image" without naming ADB,
    HDC, Bluetooth, Home Assistant, or a specific phone app.
    """

    def __init__(self, runtime: DeviceFabricRuntime, workflows_dir: Path):
        self.runtime = runtime
        self.workflows_dir = workflows_dir
        self.workflows_dir.mkdir(parents=True, exist_ok=True)

    def list_workflows(self) -> list[dict[str, Any]]:
        workflows = []
        for path in sorted(self.workflows_dir.glob("*.yaml")):
            spec = self._load(path)
            workflows.append({
                "id": spec.get("id", path.stem),
                "name": spec.get("name", path.stem),
                "path": str(path),
                "roles": spec.get("roles", {}),
            })
        return workflows

    def run(self, workflow_id: str, inputs: dict[str, Any]) -> dict[str, Any]:
        spec_path = self.workflows_dir / f"{workflow_id}.yaml"
        if not spec_path.exists():
            raise WorkflowError(f"Workflow not found: {workflow_id}")
        spec = self._load(spec_path)
        bindings = self._bind_roles(spec.get("roles", {}))
        context: dict[str, Any] = {"input": inputs, "steps": {}, "bindings": bindings}

        for step in spec.get("steps", []):
            step_id = step["id"]
            role = step["role"]
            device_id = bindings[role]["device_id"]
            action = FabricAction(
                device_id=device_id,
                capability=step["capability"],
                action=step["action"],
                payload=self._resolve(step.get("payload", {}), context),
            )
            result = self.runtime.invoke(action)
            context["steps"][step_id] = result.to_dict()
            if not result.ok:
                raise WorkflowError(f"Step {step_id} failed: {result.error or result.status}")

        return {
            "workflow_id": spec.get("id", workflow_id),
            "name": spec.get("name", workflow_id),
            "bindings": bindings,
            "steps": context["steps"],
            "outputs": self._resolve(spec.get("outputs", {}), context),
        }

    def _bind_roles(self, roles: dict[str, Any]) -> dict[str, dict[str, Any]]:
        bindings = {}
        for role, req in roles.items():
            capabilities = req.get("capabilities", [])
            explicit = req.get("device_id", "")
            if explicit:
                self.runtime.load_devices()
                device = self.runtime.devices.get(explicit)
                if not device:
                    raise WorkflowError(f"Role {role} requested missing device: {explicit}")
            else:
                matches = self.runtime.find_by_role(role, capabilities)
                if not matches:
                    raise WorkflowError(f"No device satisfies role {role} with capabilities {capabilities}")
                device = matches[0]
            bindings[role] = {"device_id": device.id, "name": device.name, "capabilities": device.capabilities}
        return bindings

    def _resolve(self, value: Any, context: dict[str, Any]) -> Any:
        if isinstance(value, dict):
            return {k: self._resolve(v, context) for k, v in value.items()}
        if isinstance(value, list):
            return [self._resolve(v, context) for v in value]
        if isinstance(value, str) and value.startswith("$"):
            return self._lookup(value[1:], context)
        return value

    @staticmethod
    def _lookup(path: str, context: dict[str, Any]) -> Any:
        current: Any = context
        for part in path.split("."):
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                raise WorkflowError(f"Cannot resolve workflow reference: ${path}")
        return current

    @staticmethod
    def _load(path: Path) -> dict[str, Any]:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise WorkflowError(f"Invalid workflow file: {path}")
        return data

    def write_result(self, result: dict[str, Any], out_path: Path) -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
