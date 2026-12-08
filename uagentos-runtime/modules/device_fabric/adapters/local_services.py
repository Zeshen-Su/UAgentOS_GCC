from __future__ import annotations

import base64
import json
import os
import shutil
import time
from pathlib import Path

from modules.device_fabric.adapters.base import DeviceRecord, DiscoveryAdapter
from modules.device_fabric.contracts import ActionResult, FabricAction, ProtocolAdapter


PROMPT_TEMPLATE = """Transform this uploaded phone photo into a refined,
print-ready AI portrait. Preserve the person's identity and expression, improve
lighting, skin tone, framing, and detail, and place the subject into a tasteful,
cinematic background suitable for a small photo printer. Avoid text and logos."""


class LocalServiceAdapter(DiscoveryAdapter, ProtocolAdapter):
    """Local capability services that keep workflows useful without hardware."""

    id = "local_services"

    def __init__(self, root: Path, data_dir: Path | None = None):
        self.root = root
        self.data_dir = data_dir or (root / "data" / "device_fabric")
        self.output_dir = self.data_dir / "local_outputs"
        self.spool_dir = self.data_dir / "local_print_spool"
        self.notification_dir = self.data_dir / "notifications"
        self.notification_log = self.data_dir / "notifications.jsonl"
        self.image_mode = os.getenv("DEVICE_FABRIC_IMAGE_MODE", os.getenv("PHOTO_BUTLER_IMAGE_MODE", "mock")).lower()
        self.image_model = os.getenv("DEVICE_FABRIC_IMAGE_MODEL", os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-2"))
        self.image_size = os.getenv("DEVICE_FABRIC_IMAGE_SIZE", os.getenv("OPENAI_IMAGE_SIZE", "1024x1536"))

    def discover(self) -> list[DeviceRecord]:
        return [
            DeviceRecord(
                id="local_service:image_enhancer",
                name="Local Image Enhancer",
                kind="service",
                transport="local",
                source=self.id,
                status="online",
                capabilities=["media.image.enhance", "image.enhance"],
                metadata={"roles": ["processor"], "mode": self.image_mode, "model": self.image_model},
            ),
            DeviceRecord(
                id="local_printer:spool",
                name="Local Print Spool",
                kind="printer",
                transport="local",
                source=self.id,
                status="online",
                capabilities=["output.print.image", "printer.print_image"],
                metadata={"roles": ["printer", "output"], "spool_dir": str(self.spool_dir)},
            ),
            DeviceRecord(
                id="local_notifier:outbox",
                name="Local Notification Outbox",
                kind="notification_sink",
                transport="local",
                source=self.id,
                status="online",
                capabilities=["communication.notification.enqueue"],
                metadata={"roles": ["notifier", "notification_sink"], "priority": 10, "outbox_dir": str(self.notification_dir)},
            ),
        ]

    def can_invoke(self, action: FabricAction) -> bool:
        return action.device_id in {"local_service:image_enhancer", "local_printer:spool", "local_notifier:outbox"}

    def invoke(self, action: FabricAction) -> ActionResult:
        if (
            action.device_id == "local_service:image_enhancer"
            and action.capability in {"media.image.enhance", "image.enhance"}
        ):
            return self._enhance_image(action)
        if (
            action.device_id == "local_printer:spool"
            and action.capability in {"output.print.image", "printer.print_image"}
        ):
            return self._copy_image(action, self.spool_dir, "spooled")
        if (
            action.device_id == "local_notifier:outbox"
            and action.capability == "communication.notification.enqueue"
        ):
            return self._enqueue_notification(action)
        return ActionResult(False, action.device_id, action.capability, action.action, "unsupported")

    def _enhance_image(self, action: FabricAction) -> ActionResult:
        source = Path(str(action.payload.get("image_path", ""))).expanduser()
        if not source.exists():
            return ActionResult(False, action.device_id, action.capability, action.action, "missing_input", error=str(source))
        self.output_dir.mkdir(parents=True, exist_ok=True)
        destination = self.output_dir / f"{source.stem}_enhanced{source.suffix or '.png'}"

        if self.image_mode == "openai":
            return self._enhance_openai(action, source, destination)
        shutil.copy2(source, destination)
        return ActionResult(True, action.device_id, action.capability, action.action, "completed", {
            "image_path": str(destination),
            "mode": self.image_mode,
            "model": None,
        })

    def _enhance_openai(self, action: FabricAction, source: Path, destination: Path) -> ActionResult:
        try:
            from openai import OpenAI
        except ImportError as exc:
            return ActionResult(
                False,
                action.device_id,
                action.capability,
                action.action,
                "missing_dependency",
                error="Install the official OpenAI SDK: pip install openai",
            )

        prompt = os.getenv("DEVICE_FABRIC_IMAGE_PROMPT", PROMPT_TEMPLATE)
        style = str(action.payload.get("style") or "").strip()
        if style:
            prompt = f"{prompt}\nRequested style: {style}"

        try:
            client = OpenAI()
            with source.open("rb") as image_file:
                result = client.images.edit(
                    model=self.image_model,
                    image=image_file,
                    prompt=prompt,
                    size=self.image_size,
                )
            image = result.data[0]
            b64_json = getattr(image, "b64_json", None)
            if not b64_json:
                return ActionResult(
                    False,
                    action.device_id,
                    action.capability,
                    action.action,
                    "empty_image_response",
                    error="OpenAI image response did not include b64_json",
                )
            destination.write_bytes(base64.b64decode(b64_json))
        except Exception as exc:
            return ActionResult(False, action.device_id, action.capability, action.action, "provider_error", error=str(exc))

        return ActionResult(True, action.device_id, action.capability, action.action, "completed", {
            "image_path": str(destination),
            "mode": "openai",
            "model": self.image_model,
            "size": self.image_size,
        })

    def _copy_image(self, action: FabricAction, out_dir: Path, key: str) -> ActionResult:
        source = Path(str(action.payload.get("image_path", ""))).expanduser()
        if not source.exists():
            return ActionResult(False, action.device_id, action.capability, action.action, "missing_input", error=str(source))
        out_dir.mkdir(parents=True, exist_ok=True)
        suffix = source.suffix or ".jpg"
        destination = out_dir / f"{source.stem}_{key}{suffix}"
        shutil.copy2(source, destination)
        payload_key = "image_path" if action.capability == "image.enhance" else "spooled_path"
        return ActionResult(True, action.device_id, action.capability, action.action, "completed", {payload_key: str(destination), "mode": "local_copy"})


    def _enqueue_notification(self, action: FabricAction) -> ActionResult:
        self.notification_dir.mkdir(parents=True, exist_ok=True)
        recipient = str(action.payload.get("recipient") or "owner")
        safe_recipient = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in recipient) or "owner"
        notification = {
            "id": action.payload.get("id") or f"note_{int(time.time() * 1000)}",
            "recipient": recipient,
            "title": action.payload.get("title") or "UAgentOS notification",
            "message": action.payload.get("message") or action.payload.get("summary") or "",
            "severity": action.payload.get("severity") or "info",
            "source": action.payload.get("source") or action.payload.get("event_source") or "uagentos",
            "event_type": action.payload.get("event_type") or "",
            "created_at": int(time.time()),
            "payload": action.payload,
        }
        line = json.dumps(notification, ensure_ascii=False)
        with self.notification_log.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        with (self.notification_dir / f"{safe_recipient}.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return ActionResult(True, action.device_id, action.capability, action.action, "queued", notification)
