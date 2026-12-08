from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ManagedProcess:
    name: str
    needle: str
    command: list[str]
    log_name: str


@dataclass(frozen=True)
class EndpointLinkProfile:
    """A protocol-neutral profile for one managed endpoint path.

    The default values currently bind to the edge camera demo, but the health
    model itself is about links: ingress process, message stream, preview
    surface, relay surface, and downstream services.
    """

    id: str = "sensing_endpoint_link"
    endpoint_config: str = "config/device_fabric/camera_tcp_endpoint.example.yaml"
    message_log_name: str = "camera_endpoint_ingress.log"
    message_pattern: str = "message type="
    stale_seconds: float = 120.0
    ingress_host: str = "127.0.0.1"
    ingress_port: int = 3333
    preview_host: str = "127.0.0.1"
    preview_port: int = 8088


class LinkHealthSupervisor:
    """Bounded self-healing for UAgentOS-managed endpoint links.

    This lives inside Device Fabric because link health is part of endpoint
    governance, not a Codex runbook.  It intentionally avoids broad OS queries:
    checks are socket-based or scoped to known UAgentOS process command lines.
    """

    def __init__(self, project_root: Path, data_dir: Path) -> None:
        self.project_root = project_root
        self.data_dir = data_dir
        self.logs_dir = data_dir / "logs"
        self.profile = EndpointLinkProfile()
        self.processes = [
            ManagedProcess(
                name="fabric_bridge",
                needle="apps/fabric_bridge/server.py",
                command=[
                    sys.executable,
                    "-u",
                    "apps/fabric_bridge/server.py",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "8791",
                    "--no-scan-on-start",
                ],
                log_name="fabric_server.log",
            ),
            ManagedProcess(
                name="endpoint_ingress",
                needle="apps/fabric_bridge/endpoint_ingress.py",
                command=[
                    sys.executable,
                    "-u",
                    "apps/fabric_bridge/endpoint_ingress.py",
                    "--config",
                    self.profile.endpoint_config,
                ],
                log_name=self.profile.message_log_name,
            ),
            ManagedProcess(
                name="vision_identity",
                needle="apps/fabric_bridge/vision_identity_service.py",
                command=[
                    sys.executable,
                    "-u",
                    "apps/fabric_bridge/vision_identity_service.py",
                    "--config",
                    "config/device_fabric/vision_identity_service.yaml",
                ],
                log_name="vision_identity_service.log",
            ),
        ]

    def status(self, *, relay_host: str = "127.0.0.1", relay_port: int = 3334) -> dict[str, Any]:
        pids = {proc.name: self._pids(proc.needle) for proc in self.processes}
        age = self._latest_message_age(self.logs_dir / self.profile.message_log_name, self.profile.message_pattern)
        stream_recent = age < self.profile.stale_seconds
        ingress_socket_open = self._port_open(self.profile.ingress_host, self.profile.ingress_port)
        relay_socket_open = self._port_open(relay_host, relay_port)
        relay_inferred_active = stream_recent
        core_processes_ready = all(
            pids[name] for name in ("fabric_bridge", "endpoint_ingress", "vision_identity")
        )
        return {
            "link_id": self.profile.id,
            "processes": pids,
            "ports": {
                "fabric_bridge": self._port_open("127.0.0.1", 8791),
                "endpoint_ingress": ingress_socket_open,
                "preview": self._port_open(self.profile.preview_host, self.profile.preview_port),
                "reverse_relay": relay_socket_open,
            },
            "evidence": {
                "message_stream_recent": stream_recent,
                "relay_active_from_recent_messages": relay_inferred_active,
                "message_log": str(self.logs_dir / self.profile.message_log_name),
            },
            "message_stream_age_seconds": round(age, 1),
            # An observation endpoint may be silent for hours when nothing
            # happens.  Business-event silence is not transport failure.
            "healthy": (
                core_processes_ready
                and self._port_open("127.0.0.1", 8791)
                and ingress_socket_open
                and self._port_open(self.profile.preview_host, self.profile.preview_port)
                and (relay_socket_open or relay_inferred_active)
            ),
        }

    def repair(
        self,
        *,
        relay_host: str = "127.0.0.1",
        relay_port: int = 3334,
        relay_target_host: str = "127.0.0.1",
        relay_target_port: int = 3333,
    ) -> dict[str, Any]:
        before = self.status(relay_host=relay_host, relay_port=relay_port)
        actions: list[str] = []

        for proc in self.processes:
            if not before["processes"].get(proc.name):
                self._start(proc)
                actions.append(f"start:{proc.name}")

        mid = self.status(relay_host=relay_host, relay_port=relay_port)
        if not mid["ports"]["endpoint_ingress"] or not mid["processes"].get("endpoint_ingress"):
            ingress = self._process_by_name("endpoint_ingress")
            if ingress:
                self._restart(ingress)
                actions.append("restart:endpoint_ingress")
                time.sleep(0.5)

        if not mid["ports"]["reverse_relay"] and not mid["evidence"]["relay_active_from_recent_messages"]:
            self._restart_reverse_relay(relay_host, relay_port, relay_target_host, relay_target_port)
            actions.append("restart:reverse_relay")
            mid = self.status(relay_host=relay_host, relay_port=relay_port)

        if not mid["ports"]["reverse_relay"] and not mid["evidence"]["relay_active_from_recent_messages"]:
            if self._start_reverse_relay(relay_host, relay_port, relay_target_host, relay_target_port):
                actions.append("start:reverse_relay")
            else:
                actions.append("defer:reverse_relay_unavailable")

        after = self.status(relay_host=relay_host, relay_port=relay_port)
        return {"before": before, "actions": actions, "after": after}

    def _process_by_name(self, name: str) -> ManagedProcess | None:
        for proc in self.processes:
            if proc.name == name:
                return proc
        return None

    def _restart(self, proc: ManagedProcess) -> None:
        for pid in self._pids(proc.needle):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        time.sleep(0.8)
        self._start(proc)

    def _start(self, proc: ManagedProcess) -> None:
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.logs_dir / proc.log_name
        env = os.environ.copy()
        env["PYTHONPATH"] = str(self.project_root)
        with log_path.open("ab") as fh:
            subprocess.Popen(
                proc.command,
                cwd=str(self.project_root),
                stdin=subprocess.DEVNULL,
                stdout=fh,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=True,
            )
        time.sleep(0.5)

    def _start_reverse_relay(self, host: str, port: int, target_host: str, target_port: int) -> bool:
        relay = Path(os.getenv("UAGENTOS_WINDOWS_RELAY_WSL", "/mnt/c/Users/Public/uagentos_tcp_relay.py"))
        python = Path(os.getenv("UAGENTOS_WINDOWS_PYTHON_WSL", "/mnt/c/Windows/py.exe"))
        if not relay.exists() or not python.exists():
            return False
        log_path = Path("/tmp/uagentos_tcp_relay_windows.log")
        command = [
            str(python),
            r"C:\Users\Public\uagentos_tcp_relay.py",
            "--listen-host",
            host,
            "--listen-port",
            str(port),
            "--target-host",
            target_host,
            "--target-port",
            str(target_port),
        ]
        with log_path.open("ab") as fh:
            subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        time.sleep(1.5)
        return self._port_open(host, port)

    def _restart_reverse_relay(self, host: str, port: int, target_host: str, target_port: int) -> bool:
        for pid in self._pids("uagentos_tcp_relay.py"):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        time.sleep(0.8)
        return self._start_reverse_relay(host, port, target_host, target_port)

    @staticmethod
    def _port_open(host: str, port: int, timeout: float = 0.6) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            try:
                sock.connect((host, port))
                return True
            except OSError:
                return False

    def _pids(self, needle: str) -> list[int]:
        try:
            proc = subprocess.run(
                ["ps", "-eo", "pid,args"],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except Exception:
            return []
        current = os.getpid()
        pids: list[int] = []
        for line in proc.stdout.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            first, _, args = stripped.partition(" ")
            if not first.isdigit():
                continue
            pid = int(first)
            if "/bin/bash -c" in args or "codex-linux-sandbox" in args:
                continue
            if pid != current and needle in args:
                pids.append(pid)
        return pids

    @staticmethod
    def _latest_message_age(log_path: Path, message_pattern: str) -> float:
        if not log_path.exists():
            return 1_000_000.0
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-300:]
        except OSError:
            return 1_000_000.0
        for line in reversed(lines):
            if message_pattern not in line or not line.startswith("[") or "]" not in line:
                continue
            stamp = line[1 : line.index("]")]
            try:
                observed = datetime.fromisoformat(stamp).timestamp()
            except ValueError:
                continue
            return max(0.0, time.time() - observed)
        return 1_000_000.0


def dump_json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)
