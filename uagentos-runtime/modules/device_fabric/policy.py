from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from modules.device_fabric.contracts import FabricAction


ALLOW = "allow"
BLOCK = "block"
REQUIRE_CONFIRMATION = "require_confirmation"


@dataclass
class PolicyDecision:
    decision: str
    risk: str = "unknown"
    reason: str = ""
    rule: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return self.decision == ALLOW

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "risk": self.risk,
            "reason": self.reason,
            "rule": self.rule,
            "metadata": self.metadata,
        }


class ActionPolicyGuard:
    """Generic action firewall for Device Fabric.

    The guard is capability/action based. It intentionally knows nothing about
    Xiaomi, Huawei, ROS, Home Assistant, or any specific product.
    """

    def __init__(self, policy_path: Path):
        self.policy_path = policy_path
        self.raw: dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        if not self.policy_path.exists():
            self.raw = {}
            return
        self.raw = yaml.safe_load(self.policy_path.read_text(encoding="utf-8")) or {}

    def evaluate(self, action: FabricAction, known_capability: bool = True, known_device: bool = True) -> PolicyDecision:
        if not self.raw:
            return PolicyDecision(ALLOW, "unknown", "No policy file loaded.", "none")
        defaults = self.raw.get("defaults", {})
        confirmation = self.raw.get("confirmation", {})
        confirm_flag = str(confirmation.get("payload_flag", "human_confirmed"))

        if not known_device:
            return PolicyDecision(BLOCK, "unknown", "Unknown device.", "defaults.unknown_device")
        if not known_capability:
            decision = str(defaults.get("unknown_capability", REQUIRE_CONFIRMATION))
            return self._confirmed_or(decision, action, confirm_flag, "Unknown capability.", "defaults.unknown_capability")

        action_rule = (self.raw.get("actions", {}) or {}).get(action.action)
        if action_rule:
            decision = str(action_rule.get("decision", ALLOW))
            return self._confirmed_or(decision, action, confirm_flag, f"Action rule: {action.action}", f"actions.{action.action}")

        capability_rule = (self.raw.get("capabilities", {}) or {}).get(action.capability)
        if capability_rule:
            decision = str(capability_rule.get("decision", ALLOW))
            risk = str(capability_rule.get("risk", "unknown"))
            result = self._confirmed_or(decision, action, confirm_flag, f"Capability rule: {action.capability}", f"capabilities.{action.capability}")
            result.risk = risk
            return result

        decision = str(defaults.get("unknown_capability", REQUIRE_CONFIRMATION))
        return self._confirmed_or(decision, action, confirm_flag, "No matching policy rule.", "defaults.unknown_capability")

    @staticmethod
    def _confirmed_or(decision: str, action: FabricAction, confirm_flag: str, reason: str, rule: str) -> PolicyDecision:
        if decision == REQUIRE_CONFIRMATION and action.payload.get(confirm_flag) is True:
            return PolicyDecision(ALLOW, "confirmed", f"Confirmed: {reason}", rule, {"confirmed_by_payload": confirm_flag})
        return PolicyDecision(decision, "unknown", reason, rule)
