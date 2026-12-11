"""Config-driven bridges from endpoint streams to semantic Fabric events."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
import threading
import time
from typing import Any, Callable

import yaml


EventCallback = Callable[[str, str, dict[str, Any]], Any]


@dataclass
class ThresholdEpisode:
    """Turn noisy scalar samples into one event per physical episode."""

    enter_below_or_equal: float
    exit_above_or_equal: float
    enter_samples: int = 1
    exit_samples: int = 1
    active: bool = False
    _enter_count: int = 0
    _exit_count: int = 0

    def observe(self, value: float) -> str | None:
        if self.active:
            if value >= self.exit_above_or_equal:
                self._exit_count += 1
                if self._exit_count >= self.exit_samples:
                    self.active = False
                    self._exit_count = 0
                    self._enter_count = 0
                    return "exited"
            else:
                self._exit_count = 0
            return None

        if value <= self.enter_below_or_equal:
            self._enter_count += 1
            if self._enter_count >= self.enter_samples:
                self.active = True
                self._enter_count = 0
                self._exit_count = 0
                return "entered"
        else:
            self._enter_count = 0
        return None


class RegexScalarParser:
    def __init__(self, pattern: str, value_group: str = "value"):
        self.pattern = re.compile(pattern)
        self.value_group = value_group

    def parse(self, line: str) -> float | None:
        match = self.pattern.search(line)
        if not match:
            return None
        try:
            return float(match.group(self.value_group))
        except (IndexError, KeyError, TypeError, ValueError):
            return None


class EndpointStreamSupervisor:
    """Run declared endpoint streams and emit debounced semantic events.

    The supervisor has no knowledge of board brands, transports, sensor names,
    or notification targets. Those are deployment declarations in YAML.
    """

    def __init__(self, config_path: Path, emit: EventCallback):
        self.config_path = config_path
        self.emit = emit
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._processes: set[subprocess.Popen] = set()
        self._lock = threading.Lock()

    def start(self) -> None:
        if self._threads or not self.config_path.exists():
            return
        raw = yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}
        for spec in raw.get("streams", []) or []:
            if not bool(spec.get("enabled", True)):
                continue
            thread = threading.Thread(
                target=self._run_stream,
                args=(spec,),
                name=f"endpoint-stream-{spec.get('id', 'unnamed')}",
                daemon=True,
            )
            self._threads.append(thread)
            thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            processes = list(self._processes)
        for process in processes:
            try:
                process.terminate()
            except OSError:
                pass
        for thread in self._threads:
            thread.join(timeout=2.0)
        self._threads.clear()

    def _run_stream(self, spec: dict[str, Any]) -> None:
        stream_id = str(spec.get("id", "unnamed"))
        transport = spec.get("transport", {}) or {}
        parser_spec = spec.get("parser", {}) or {}
        state_spec = spec.get("state", {}) or {}
        event_spec = spec.get("event", {}) or {}
        argv = [str(item) for item in transport.get("argv", []) or []]
        if not argv:
            print(f"[EndpointStream] {stream_id}: missing transport.argv")
            return
        parser = RegexScalarParser(
            str(parser_spec.get("pattern", r"(?P<value>[-+]?\d+(?:\.\d+)?)")),
            str(parser_spec.get("value_group", "value")),
        )
        episode = ThresholdEpisode(
            enter_below_or_equal=float(state_spec["enter_below_or_equal"]),
            exit_above_or_equal=float(state_spec["exit_above_or_equal"]),
            enter_samples=max(1, int(state_spec.get("enter_samples", 1))),
            exit_samples=max(1, int(state_spec.get("exit_samples", 1))),
        )
        restart_seconds = max(0.1, float(transport.get("restart_seconds", 2.0)))

        while not self._stop.is_set():
            process = None
            try:
                process = subprocess.Popen(
                    argv,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding=str(transport.get("encoding", "utf-8")),
                    errors="replace",
                    bufsize=1,
                )
                with self._lock:
                    self._processes.add(process)
                print(f"[EndpointStream] {stream_id}: connected pid={process.pid}")
                assert process.stdout is not None
                for line in process.stdout:
                    if self._stop.is_set():
                        break
                    value = parser.parse(line)
                    if value is None:
                        continue
                    transition = episode.observe(value)
                    if transition != "entered":
                        continue
                    payload = dict(event_spec.get("payload", {}) or {})
                    payload.update({
                        "stream_id": stream_id,
                        "value": value,
                        "unit": str(parser_spec.get("unit", "")),
                        "observed_at": datetime.now(timezone.utc).isoformat(),
                    })
                    routed = self.emit(
                        str(event_spec["type"]),
                        str(event_spec.get("source", f"endpoint:{stream_id}")),
                        payload,
                    )
                    print(f"[EndpointStream] {stream_id}: emitted entered value={value} routed={routed}")
            except Exception as exc:
                print(f"[EndpointStream] {stream_id}: stream error: {exc}")
            finally:
                if process is not None:
                    with self._lock:
                        self._processes.discard(process)
                    if process.poll() is None:
                        try:
                            process.terminate()
                        except OSError:
                            pass
            self._stop.wait(restart_seconds)
