from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class CapabilityDefinition:
    name: str
    actions: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    description: str = ""
    schema: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "actions": self.actions,
            "aliases": self.aliases,
            "description": self.description,
            "schema": self.schema,
        }


class CapabilityRegistry:
    """Capability ABI registry for Device Fabric.

    Capabilities are the stable interface. Protocol adapters and workflows can
    evolve independently as long as they expose the same capability/action
    contract.
    """

    def __init__(self, registry_path: Path):
        self.registry_path = registry_path
        self.namespaces: dict[str, Any] = {}
        self.capabilities: dict[str, CapabilityDefinition] = {}
        self.aliases: dict[str, str] = {}
        self.load()

    def load(self) -> None:
        if not self.registry_path.exists():
            self.namespaces = {}
            self.capabilities = {}
            self.aliases = {}
            return
        raw = yaml.safe_load(self.registry_path.read_text(encoding="utf-8")) or {}
        self.namespaces = raw.get("namespaces", {})
        self.capabilities = {}
        self.aliases = {}
        for name, item in (raw.get("capabilities", {}) or {}).items():
            definition = CapabilityDefinition(
                name=name,
                actions=list(item.get("actions", [])),
                aliases=list(item.get("aliases", [])),
                description=str(item.get("description", "")),
                schema=item.get("schema", {}) or {},
            )
            self.capabilities[name] = definition
            for alias in definition.aliases:
                self.aliases[alias] = name

    def canonical(self, capability: str) -> str:
        return self.aliases.get(capability, capability)

    def has(self, capability: str) -> bool:
        return self.canonical(capability) in self.capabilities

    def supports_action(self, capability: str, action: str) -> bool:
        definition = self.capabilities.get(self.canonical(capability))
        if not definition:
            return False
        return not definition.actions or action in definition.actions

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.registry_path),
            "namespaces": self.namespaces,
            "capabilities": {
                name: definition.to_dict()
                for name, definition in sorted(self.capabilities.items())
            },
            "aliases": dict(sorted(self.aliases.items())),
        }
