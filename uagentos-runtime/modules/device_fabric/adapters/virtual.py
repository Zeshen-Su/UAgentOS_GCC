from __future__ import annotations

import shutil
from pathlib import Path

from modules.device_fabric.adapters.base import DeviceRecord, DiscoveryAdapter
from modules.device_fabric.contracts import ActionResult, FabricAction, ProtocolAdapter


class VirtualDeviceAdapter(DiscoveryAdapter, ProtocolAdapter):
    """Deterministic adapter for architecture tests and offline demos."""

    id = "virtual"

    def __init__(self, root: Path, enabled: bool = True):
        self.root = root
        self.enabled = enabled
        self.spool_dir = root / "data" / "device_fabric" / "virtual_spool"

    def discover(self) -> list[DeviceRecord]:
        if not self.enabled:
            return []
        return [
            DeviceRecord(
                id="virtual_phone:camera",
                name="Virtual Phone Camera",
                kind="phone",
                transport="virtual",
                source=self.id,
                status="online",
                capabilities=["media.photo.capture", "media.photo.upload", "photo.capture", "photo.upload", "phone_input"],
                metadata={"roles": ["phone", "input"], "app_channel": "uagentos_mobile"},
            ),
            DeviceRecord(
                id="virtual_image:enhancer",
                name="Virtual Image Enhancer",
                kind="service",
                transport="virtual",
                source=self.id,
                status="online",
                capabilities=["media.image.enhance", "image.enhance"],
                metadata={"roles": ["processor"], "mode": "copy"},
            ),
            DeviceRecord(
                id="virtual_sensor:camera_watch",
                name="Virtual Camera Watch Endpoint",
                kind="sensor",
                transport="virtual",
                source=self.id,
                status="online",
                capabilities=["environment.vision.detect", "environment.alert", "device.state.observe"],
                metadata={"roles": ["sensor", "observer", "monitor"], "model": "virtual_yolo"},
            ),
            DeviceRecord(
                id="virtual_printer:photo",
                name="Virtual Photo Printer",
                kind="printer",
                transport="virtual",
                source=self.id,
                status="online",
                capabilities=["output.print.image", "printer.print_image"],
                metadata={"roles": ["printer", "output"], "spool_dir": str(self.spool_dir)},
            ),
        ]

    def can_invoke(self, action: FabricAction) -> bool:
        return action.device_id.startswith("virtual_")

    def invoke(self, action: FabricAction) -> ActionResult:
        if action.capability in {"media.image.enhance", "image.enhance"} and action.action in {"enhance", "process"}:
            return self._enhance(action)
        if action.capability in {"output.print.image", "printer.print_image"} and action.action in {"print", "stage"}:
            return self._print(action)
        if (
            action.capability.startswith("media.photo.") or action.capability.startswith("photo.")
        ) and action.action in {"capture", "upload"}:
            return ActionResult(True, action.device_id, action.capability, action.action, "accepted", action.payload)
        return ActionResult(False, action.device_id, action.capability, action.action, "unsupported", error="Virtual adapter does not implement this action.")

    def _enhance(self, action: FabricAction) -> ActionResult:
        source = Path(str(action.payload.get("image_path", ""))).expanduser()
        if not source.exists():
            return ActionResult(False, action.device_id, action.capability, action.action, "missing_input", error=str(source))
        out_dir = self.root / "data" / "device_fabric" / "virtual_outputs"
        out_dir.mkdir(parents=True, exist_ok=True)
        destination = out_dir / f"{source.stem}_enhanced{source.suffix or '.jpg'}"
        shutil.copy2(source, destination)
        return ActionResult(True, action.device_id, action.capability, action.action, "completed", {"image_path": str(destination), "mode": "virtual_copy"})

    def _print(self, action: FabricAction) -> ActionResult:
        source = Path(str(action.payload.get("image_path", ""))).expanduser()
        if not source.exists():
            return ActionResult(False, action.device_id, action.capability, action.action, "missing_input", error=str(source))
        self.spool_dir.mkdir(parents=True, exist_ok=True)
        destination = self.spool_dir / source.name
        shutil.copy2(source, destination)
        return ActionResult(True, action.device_id, action.capability, action.action, "staged", {"spooled_path": str(destination), "mode": "virtual_printer"})
