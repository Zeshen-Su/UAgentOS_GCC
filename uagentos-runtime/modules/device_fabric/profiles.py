from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class ProtocolSurface:
    id: str
    transport: str
    direction: str = "bidirectional"
    address: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "transport": self.transport,
            "direction": self.direction,
            "address": self.address,
            "metadata": self.metadata,
        }


@dataclass
class EntityProfile:
    """Protocol-neutral description of a connectable thing.

    This borrows the useful part of e-URDF, but deliberately avoids becoming
    robot-only. A profile can describe a phone, app, browser, sensor, printer,
    robot, cloud service, local daemon, or composite room.
    """

    id: str
    name: str
    kind: str
    version: int = 1
    description: str = ""
    surfaces: list[ProtocolSurface] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    state: dict[str, Any] = field(default_factory=dict)
    safety: dict[str, Any] = field(default_factory=dict)
    resources: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "version": self.version,
            "description": self.description,
            "surfaces": [surface.to_dict() for surface in self.surfaces],
            "capabilities": self.capabilities,
            "state": self.state,
            "safety": self.safety,
            "resources": self.resources,
            "metadata": self.metadata,
        }


class EntityProfileRegistry:
    def __init__(self, profiles_dir: Path):
        self.profiles_dir = profiles_dir
        self.profiles: dict[str, EntityProfile] = {}
        self.load()

    def load(self) -> None:
        self.profiles = {}
        if not self.profiles_dir.exists():
            return
        for path in sorted(self.profiles_dir.glob("*.yaml")):
            profile = self._load_profile(path)
            self.profiles[profile.id] = profile

    def list_profiles(self) -> list[dict[str, Any]]:
        return [profile.to_dict() for profile in self.profiles.values()]

    def get(self, profile_id: str) -> EntityProfile | None:
        return self.profiles.get(profile_id)

    @staticmethod
    def _load_profile(path: Path) -> EntityProfile:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return EntityProfile(
            id=str(raw["id"]),
            name=str(raw.get("name", raw["id"])),
            kind=str(raw.get("kind", "thing")),
            version=int(raw.get("version", 1)),
            description=str(raw.get("description", "")),
            surfaces=[
                ProtocolSurface(
                    id=str(item["id"]),
                    transport=str(item["transport"]),
                    direction=str(item.get("direction", "bidirectional")),
                    address=str(item.get("address", "")),
                    metadata=item.get("metadata", {}) or {},
                )
                for item in raw.get("surfaces", [])
            ],
            capabilities=list(raw.get("capabilities", [])),
            state=raw.get("state", {}) or {},
            safety=raw.get("safety", {}) or {},
            resources=list(raw.get("resources", [])),
            metadata=raw.get("metadata", {}) or {},
        )
