from __future__ import annotations

import json
import os
import urllib.error
import urllib.request


class HomeAssistantAdapter:
    """Small REST bridge to Home Assistant.

    This is useful for Xiaomi devices that Home Assistant can expose as
    entities. Xiaomi photo printers are not listed in the official Xiaomi Home
    integration support matrix, so this adapter is a bridge when an entity
    exists, not a promise that every Xiaomi product is supported.
    """

    def __init__(self, base_url: str | None = None, token: str | None = None):
        self.base_url = (base_url or os.getenv("HOME_ASSISTANT_URL", "")).rstrip("/")
        self.token = token or os.getenv("HOME_ASSISTANT_TOKEN", "")

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.token)

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        if not self.configured:
            return {"ok": False, "error": "HOME_ASSISTANT_URL and HOME_ASSISTANT_TOKEN are required"}
        data = None
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + path,
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8")
                return {"ok": True, "status": resp.status, "data": json.loads(raw) if raw else None}
        except urllib.error.HTTPError as exc:
            return {"ok": False, "status": exc.code, "error": exc.read().decode("utf-8", errors="replace")}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def states(self) -> dict:
        return self._request("GET", "/api/states")

    def call_service(self, domain: str, service: str, payload: dict) -> dict:
        return self._request("POST", f"/api/services/{domain}/{service}", payload)
