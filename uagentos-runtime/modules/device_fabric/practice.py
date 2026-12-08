from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from modules.device_fabric.contracts import now_iso


class PracticeRecorder:
    """Generic execution episode recorder for Device Fabric.

    ROS-style systems often record robot traces. UAgentOS records broader
    episodes: software APIs, app bridges, phones, sensors, printers, robots,
    local services, and cloud providers all share the same practice envelope.
    """

    def __init__(self, practice_dir: Path):
        self.practice_dir = practice_dir
        self.practice_dir.mkdir(parents=True, exist_ok=True)

    def record_workflow(
        self,
        workflow_id: str,
        inputs: dict[str, Any],
        result: dict[str, Any] | None = None,
        error: str = "",
    ) -> dict[str, Any]:
        stamp = now_iso().replace(":", "").replace("-", "")
        status = "failed" if error else "completed"
        result_snapshot = json.loads(json.dumps(result or {}, ensure_ascii=False))
        payload = {
            "episode_id": f"{stamp}_{workflow_id}",
            "type": "workflow",
            "workflow_id": workflow_id,
            "status": status,
            "inputs": inputs,
            "result": result_snapshot,
            "error": error,
            "created_at": now_iso(),
        }
        out_path = self.practice_dir / f"{payload['episode_id']}.json"
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"path": str(out_path), **payload}

    def list_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        items = []
        for path in sorted(self.practice_dir.glob("*.json"), reverse=True)[:limit]:
            try:
                items.append(json.loads(path.read_text(encoding="utf-8")))
            except json.JSONDecodeError:
                items.append({"path": str(path), "status": "unreadable"})
        return items
