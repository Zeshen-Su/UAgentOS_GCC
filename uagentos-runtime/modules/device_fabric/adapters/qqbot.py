from __future__ import annotations

import asyncio
import base64
import mimetypes
import os
import threading
from pathlib import Path
from typing import Any

import yaml

from gateways.qqbot.api import (
    get_access_token,
    send_c2c_image_message,
    send_c2c_message,
    send_group_image_message,
    send_group_message,
)
from modules.device_fabric.adapters.base import DeviceRecord, DiscoveryAdapter
from modules.device_fabric.contracts import ActionResult, FabricAction, ProtocolAdapter


class QQBotNotificationAdapter(DiscoveryAdapter, ProtocolAdapter):
    """QQ as a human-facing notification endpoint for Device Fabric.

    This adapter does not make QQ special in the core. It exposes QQ as a
    capability-bearing endpoint, the same way a phone app, Feishu bot, email
    gateway, or desktop tray could expose notification delivery.
    """

    id = "qqbot_notification"

    def __init__(self, root: Path, config: dict[str, Any] | None = None):
        self.root = root
        self.config = {**self._load_default_config(root), **(config or {})}
        self.app_id = os.getenv("UAGENTOS_QQBOT_APP_ID") or str(self.config.get("app_id") or "")
        self.client_secret = os.getenv("UAGENTOS_QQBOT_CLIENT_SECRET") or str(self.config.get("client_secret") or "")
        self.user_openid = os.getenv("UAGENTOS_QQ_NOTIFY_USER_OPENID") or str(
            self.config.get("notify_user_openid") or self.config.get("default_user_openid") or ""
        )
        self.group_openid = os.getenv("UAGENTOS_QQ_NOTIFY_GROUP_OPENID") or str(
            self.config.get("notify_group_openid") or self.config.get("default_group_openid") or ""
        )
        self.default_recipient = os.getenv("UAGENTOS_QQ_NOTIFY_RECIPIENT") or str(
            self.config.get("notify_recipient") or "owner"
        )
        self.default_target = os.getenv("UAGENTOS_QQ_NOTIFY_TARGET") or str(
            self.config.get("notify_target") or ("group" if self.group_openid else "c2c")
        )

    @staticmethod
    def _load_default_config(root: Path) -> dict[str, Any]:
        path = root / "config" / "capabilities.yaml"
        if not path.exists():
            return {}
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            return ((raw.get("modules") or {}).get("qqbot") or {})
        except Exception:
            return {}

    def discover(self) -> list[DeviceRecord]:
        if not self.app_id or not self.client_secret:
            return []
        if not self.user_openid and not self.group_openid:
            return [DeviceRecord(
                id="qqbot:notify_config",
                name="QQ Bot notification endpoint needs recipient openid",
                kind="diagnostic",
                transport="qqbot",
                source=self.id,
                status="needs_recipient",
                metadata={
                    "reason": "Set notify_user_openid/notify_group_openid in config or UAGENTOS_QQ_NOTIFY_* env vars.",
                },
            )]
        return [DeviceRecord(
            id="qqbot:notify",
            name="QQ Bot notification endpoint",
            kind="notification_sink",
            transport="qqbot",
            source=self.id,
            status="configured",
            capabilities=["communication.notification.enqueue", "communication.message.send"],
            metadata={
                "roles": ["notifier", "notification_sink", "human_interface"],
                "priority": 80,
                "recipient": self.default_recipient,
                "target": self.default_target,
                "attachment_types": ["image"],
                "has_user_openid": bool(self.user_openid),
                "has_group_openid": bool(self.group_openid),
            },
        )]

    def can_invoke(self, action: FabricAction) -> bool:
        return action.device_id == "qqbot:notify" and action.capability == "communication.notification.enqueue"

    def invoke(self, action: FabricAction) -> ActionResult:
        if not self.app_id or not self.client_secret:
            return ActionResult(False, action.device_id, action.capability, action.action, "missing_credentials")
        message = self._format_message(action.payload)
        images = self._extract_images(action.payload)
        target = str(action.payload.get("target") or self.default_target).lower()
        user_openid = str(action.payload.get("user_openid") or self.user_openid)
        group_openid = str(action.payload.get("group_openid") or self.group_openid)
        try:
            if target == "group" and group_openid:
                response = self._run_async(self._send_group(group_openid, message, images))
                channel = "group"
                recipient = group_openid
            elif user_openid:
                response = self._run_async(self._send_c2c(user_openid, message, images))
                channel = "c2c"
                recipient = user_openid
            elif group_openid:
                response = self._run_async(self._send_group(group_openid, message, images))
                channel = "group"
                recipient = group_openid
            else:
                return ActionResult(False, action.device_id, action.capability, action.action, "missing_recipient")
        except Exception as exc:
            return ActionResult(False, action.device_id, action.capability, action.action, "provider_error", error=str(exc))
        provider_error = self._provider_error(response)
        if provider_error:
            return ActionResult(False, action.device_id, action.capability, action.action, "provider_rejected", {
                "channel": channel,
                "message": message,
                "provider_response": response,
            }, error=provider_error)
        return ActionResult(True, action.device_id, action.capability, action.action, "sent", {
            "channel": channel,
            "message": message,
            "image_count": len(images),
            "provider_response": response,
        })

    @staticmethod
    def _provider_error(response: dict) -> str:
        if not isinstance(response, dict):
            return ""
        if "primary" in response:
            primary_error = QQBotNotificationAdapter._provider_error(response.get("primary"))
            if primary_error:
                return primary_error
            for item in response.get("extra") or []:
                item_error = QQBotNotificationAdapter._provider_error(item)
                if item_error:
                    return item_error
            return ""
        if "fallback_text" in response:
            return QQBotNotificationAdapter._provider_error(response.get("fallback_text"))
        code = response.get("code") or response.get("err_code") or response.get("error")
        message = str(response.get("message") or response.get("error_description") or "").strip()
        if code or (message and "成功" not in message.lower()):
            details = [str(part) for part in (code, message) if part]
            return ": ".join(details) or "provider_rejected"
        return ""

    @staticmethod
    def _run_async(coro):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)

        result = {}

        def runner() -> None:
            try:
                result["value"] = asyncio.run(coro)
            except Exception as exc:
                result["error"] = exc

        thread = threading.Thread(target=runner, daemon=True)
        thread.start()
        thread.join()
        if "error" in result:
            raise result["error"]
        return result.get("value", {})

    async def _send_c2c(self, openid: str, message: str, images: list[str]) -> dict:
        token = await get_access_token(self.app_id, self.client_secret)
        if not images:
            return await send_c2c_message(token, openid, message)
        try:
            response = await send_c2c_image_message(token, openid, images[0], content=message)
            extra = []
            for image in images[1:]:
                extra.append(await send_c2c_image_message(token, openid, image))
            if extra:
                response = {"primary": response, "extra": extra}
            return response
        except Exception as exc:
            text_response = await send_c2c_message(token, openid, f"{message}\n[图像证据发送失败：{exc}]")
            return {"fallback_text": text_response, "image_error": str(exc)}

    async def _send_group(self, openid: str, message: str, images: list[str]) -> dict:
        token = await get_access_token(self.app_id, self.client_secret)
        if not images:
            return await send_group_message(token, openid, message)
        try:
            response = await send_group_image_message(token, openid, images[0], content=message)
            extra = []
            for image in images[1:]:
                extra.append(await send_group_image_message(token, openid, image))
            if extra:
                response = {"primary": response, "extra": extra}
            return response
        except Exception as exc:
            text_response = await send_group_message(token, openid, f"{message}\n[图像证据发送失败：{exc}]")
            return {"fallback_text": text_response, "image_error": str(exc)}

    def _extract_images(self, payload: dict[str, Any]) -> list[str]:
        images: list[str] = []

        def add(value: Any) -> None:
            if not value:
                return
            if isinstance(value, dict):
                kind = str(value.get("kind") or value.get("type") or "image").lower()
                if kind not in {"image", "photo", "frame"}:
                    return
                add(value.get("url") or value.get("data_url") or value.get("path") or value.get("image_path"))
                return
            raw = str(value)
            if raw.startswith(("http://", "https://", "data:image/")):
                images.append(raw)
                return
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = self.root / path
            if not path.exists() or not path.is_file():
                return
            if path.stat().st_size > int(self.config.get("max_inline_image_bytes", 4 * 1024 * 1024)):
                return
            mime = mimetypes.guess_type(path.name)[0] or "image/png"
            if not mime.startswith("image/"):
                return
            images.append(f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}")

        for key in ("image", "image_url", "image_path", "frame_path"):
            add(payload.get(key))
        for key in ("attachments", "evidence", "media"):
            value = payload.get(key)
            if isinstance(value, list):
                for item in value:
                    add(item)
            else:
                add(value)

        deduped: list[str] = []
        for image in images:
            if image not in deduped:
                deduped.append(image)
        return deduped[: int(self.config.get("max_images_per_notification", 1))]

    @staticmethod
    def _format_message(payload: dict[str, Any]) -> str:
        title_value = payload.get("title")
        title = "UAgentOS notice" if title_value is None else str(title_value).strip()
        message = str(payload.get("message") or payload.get("summary") or "").strip()
        lines = [title] if title else []
        if message:
            lines.append(message)
        return "\n".join(lines)
