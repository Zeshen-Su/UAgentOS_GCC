from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path


class PhoneBridgeRegistry:
    """Registry for phone metadata registered for LAN experiments."""

    def __init__(self, data_dir: Path):
        self.path = data_dir / "phones.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def all(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def register(self, device_name: str, ip: str, user_agent: str = "") -> dict:
        phones = self.all()
        phone_id = device_name.strip().lower().replace(" ", "_") or ip.replace(".", "_")
        record = {
            "id": phone_id,
            "device_name": device_name,
            "ip": ip,
            "user_agent": user_agent,
            "last_seen": datetime.now().isoformat(timespec="seconds"),
            "role": "input_phone",
        }
        phones[phone_id] = record
        self.path.write_text(json.dumps(phones, ensure_ascii=False, indent=2), encoding="utf-8")
        return record
