#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fcntl
import glob
import json
import socket
import struct
import subprocess
import sys
import termios
import threading
import time
import urllib.request
import zlib
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.device_fabric.module import DeviceFabricModule


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def deep_get(data: dict, path: str, default: Any = None) -> Any:
    cur: Any = data
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def resolve_value(spec: Any, context: dict[str, Any]) -> Any:
    if isinstance(spec, str):
        if spec.startswith("$message."):
            return deep_get(context["message"], spec[len("$message.") :])
        if spec.startswith("$endpoint."):
            return deep_get(context["endpoint"], spec[len("$endpoint.") :])
        try:
            return spec.format(**context.get("message", {}), endpoint=context.get("endpoint", {}))
        except Exception:
            return spec
    if isinstance(spec, list):
        return [resolve_value(item, context) for item in spec]
    if isinstance(spec, dict):
        return {key: resolve_value(value, context) for key, value in spec.items()}
    return spec


def png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def gray_png_bytes(pixels: bytes, width: int, height: int, scale: int = 8) -> bytes:
    out_w = width * scale
    out_h = height * scale
    rows = []
    for y in range(out_h):
        src_y = y // scale
        row = bytearray()
        for x in range(out_w):
            gray = pixels[src_y * width + (x // scale)]
            row.extend((gray, gray, gray))
        rows.append(b"\x00" + bytes(row))
    raw = b"".join(rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", out_w, out_h, 8, 2, 0, 0, 0))
        + png_chunk(b"IDAT", zlib.compress(raw, 6))
        + png_chunk(b"IEND", b"")
    )


class PreviewSink:
    def __init__(self, config: dict[str, Any], endpoint: dict[str, Any]) -> None:
        self.enabled = bool(config.get("enabled", False))
        self.endpoint = endpoint
        self.output_dir = Path(str(config.get("output_dir", PROJECT_ROOT / "data" / "endpoint_ingress")))
        if not self.output_dir.is_absolute():
            self.output_dir = PROJECT_ROOT / self.output_dir
        self.frames_dir = self.output_dir / "frames"
        self.scale = int(config.get("scale", 8))
        self.latest_frame = -1
        self.latest_png = b""
        self.latest_frame_path: Path | None = None
        self.frame_paths: dict[int, Path] = {}
        self.latest_meta: dict[str, Any] = {"endpoint": endpoint.get("id"), "updated_at": now_iso()}
        self.frames: dict[int, dict[str, Any]] = {}
        self.lock = threading.Condition()
        if self.enabled:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            self.frames_dir.mkdir(parents=True, exist_ok=True)
            self._write_preview_page()

    def serve(self, host: str, port: int) -> None:
        if not self.enabled:
            return
        sink = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.path in ("/", "/preview.html"):
                    self._send_file(sink.output_dir / "preview.html", "text/html; charset=utf-8")
                    return
                if self.path.startswith("/latest_meta.json"):
                    self._send_file(sink.output_dir / "latest_meta.json", "application/json; charset=utf-8")
                    return
                if self.path.startswith("/latest_frame.png"):
                    self._send_file(sink.output_dir / "latest_frame.png", "image/png")
                    return
                if self.path.startswith("/stream.mjpg"):
                    self._stream()
                    return
                self.send_error(HTTPStatus.NOT_FOUND)

            def _send_file(self, path: Path, content_type: str) -> None:
                if not path.exists():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                body = path.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _stream(self) -> None:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                last_frame = -1
                while True:
                    with sink.lock:
                        sink.lock.wait_for(lambda: sink.latest_frame != last_frame and sink.latest_png, timeout=2.0)
                        frame = sink.latest_frame
                        png = sink.latest_png
                    if not png or frame == last_frame:
                        continue
                    last_frame = frame
                    try:
                        self.wfile.write(b"--frame\r\n")
                        self.wfile.write(b"Content-Type: image/png\r\n")
                        self.wfile.write(f"X-Frame-Number: {frame}\r\n".encode("ascii"))
                        self.wfile.write(f"Content-Length: {len(png)}\r\n\r\n".encode("ascii"))
                        self.wfile.write(png)
                        self.wfile.write(b"\r\n")
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        return

        ThreadingHTTPServer((host, port), Handler).serve_forever()

    def set_meta(self, **kwargs: Any) -> None:
        if not self.enabled:
            return
        self.latest_meta.update(kwargs)
        self.latest_meta["updated_at"] = now_iso()
        (self.output_dir / "latest_meta.json").write_text(
            json.dumps(self.latest_meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def accept_gray8_chunk(self, msg: dict, frame_config: dict[str, Any]) -> None:
        if not self.enabled:
            return None
        fields = frame_config.get("fields", {})
        width = int(msg.get(fields.get("width", "w"), 0))
        height = int(msg.get(fields.get("height", "h"), 0))
        frame = int(msg.get(fields.get("frame", "frame"), 0))
        chunk = int(msg.get(fields.get("chunk", "chunk"), -1))
        chunks = int(msg.get(fields.get("chunks", "chunks"), 0))
        data = msg.get(fields.get("data", "data"), "")
        if width <= 0 or height <= 0 or chunk < 0 or chunks <= 0 or chunk >= chunks:
            return None
        part = bytes.fromhex(str(data))
        expected_part = width * height // chunks
        if len(part) != expected_part:
            print(f"[preview] bad chunk frame={frame} chunk={chunk} got={len(part)} expected={expected_part}", flush=True)
            return None
        slot = self.frames.setdefault(frame, {"chunks": chunks, "parts": {}})
        slot["parts"][chunk] = part
        for key in [key for key in self.frames if key < frame - 5]:
            self.frames.pop(key, None)
        if len(slot["parts"]) != chunks:
            return None
        pixels = b"".join(slot["parts"][idx] for idx in range(chunks))
        self.frames.pop(frame, None)
        if len(pixels) != width * height:
            return None
        png = gray_png_bytes(pixels, width, height, self.scale)
        frame_path = self.frames_dir / f"frame_{frame:08d}.png"
        frame_path.write_bytes(png)
        (self.output_dir / "latest_frame.png").write_bytes(png)
        self.frame_paths[frame] = frame_path
        for old_frame in [key for key in self.frame_paths if key < frame - 120]:
            old_path = self.frame_paths.pop(old_frame, None)
            if old_path:
                try:
                    old_path.unlink()
                except FileNotFoundError:
                    pass
        with self.lock:
            self.latest_frame = frame
            self.latest_png = png
            self.latest_frame_path = frame_path
            self.lock.notify_all()
        self.set_meta(frame=frame, frame_size=f"{width}x{height}", frame_path=str(frame_path))
        return frame, frame_path

    def event_frame_path(self, frame: int) -> Path | None:
        if not self.enabled:
            return None
        if frame in self.frame_paths:
            return self.frame_paths[frame]
        return None

    def _write_preview_page(self) -> None:
        self.set_meta(status="waiting")
        title = self.endpoint.get("name") or self.endpoint.get("id") or "Endpoint"
        (self.output_dir / "preview.html").write_text(
            f"""<!doctype html>
<meta charset="utf-8">
<title>{title}</title>
<style>
body{{margin:0;background:#10141b;color:#e8edf6;font:14px system-ui,sans-serif;display:grid;place-items:center;min-height:100vh}}
main{{display:grid;gap:12px;text-align:center}}
img{{image-rendering:pixelated;border:1px solid #394150;background:#000;max-width:90vw;max-height:78vh}}
.meta{{color:#aeb8c8}}
</style>
<main>
  <img src="stream.mjpg">
  <div>{title}</div>
  <div class="meta" id="meta">waiting...</div>
</main>
<script>
setInterval(async()=>{{
  try {{
    const r=await fetch('latest_meta.json?ts='+Date.now());
    const j=await r.json();
    meta.textContent=`state=${{j.state ?? '-'}} frame=${{j.frame ?? '-'}} event=${{j.last_event ?? '-'}}`;
  }} catch(_) {{}}
}},1000);
</script>
""",
            encoding="utf-8",
        )


class FabricClient:
    def __init__(self, config: dict[str, Any]) -> None:
        self.url = str(config.get("url") or "http://127.0.0.1:8791").rstrip("/")
        self.direct_fallback = bool(config.get("direct_fallback", True))
        data_dir = Path(str(config.get("data_dir", PROJECT_ROOT / "data" / "device_fabric")))
        self.data_dir = data_dir if data_dir.is_absolute() else PROJECT_ROOT / data_dir
        self._direct: DeviceFabricModule | None = None

    def register(self, endpoint: dict[str, Any]) -> None:
        record = {
            "id": endpoint["id"],
            "name": endpoint.get("name", endpoint["id"]),
            "kind": endpoint.get("kind", "endpoint"),
            "transport": endpoint.get("transport", "ingress"),
            "status": "online",
            "address": endpoint.get("address", ""),
            "capabilities": endpoint.get("capabilities", []),
            "metadata": endpoint.get("metadata", {}),
        }
        try:
            self._post("/api/devices/register", {"record": record})
            print(f"[fabric] registered {record['id']} through HTTP bridge", flush=True)
        except Exception as exc:
            if not self.direct_fallback:
                raise
            print(f"[fabric] HTTP unavailable for register ({exc}); using in-process fabric", flush=True)
            self.direct().register_manual(record)

    def emit(self, event_type: str, source: str, payload: dict[str, Any]) -> dict:
        event = {"type": event_type, "source": source, "payload": payload}
        try:
            result = self._post("/api/events", event)
            print(f"[fabric] emitted {event_type} delivered_live={result.get('delivered_live')}", flush=True)
            return result
        except Exception as exc:
            if not self.direct_fallback:
                raise
            print(f"[fabric] HTTP unavailable for event ({exc}); using in-process fabric", flush=True)
            return self.direct().emit_event(event_type, source, payload)

    def direct(self) -> DeviceFabricModule:
        if self._direct is None:
            module = DeviceFabricModule(config={
                "project_root": str(PROJECT_ROOT),
                "data_dir": str(self.data_dir),
                "event_routes": str(PROJECT_ROOT / "config" / "device_fabric" / "event_routes.yaml"),
                "virtual_devices": True,
            })
            module.initialize(None)
            module.scan(include_ble=False)
            self._direct = module
        return self._direct

    def _post(self, path: str, payload: dict[str, Any]) -> dict:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.url + path,
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            return json.loads(resp.read().decode("utf-8"))


class EventGate:
    def __init__(
        self,
        throttle_seconds: float,
        *,
        inactive_grace_seconds: float = 0.0,
        emit_on_change: bool = True,
        repeat_while_active: bool = True,
        min_active_messages: int = 1,
    ) -> None:
        self.throttle_seconds = throttle_seconds
        self.inactive_grace_seconds = inactive_grace_seconds
        self.emit_on_change = emit_on_change
        self.repeat_while_active = repeat_while_active
        self.min_active_messages = max(1, min_active_messages)
        self.last_emit_at = 0.0
        self.last_active = False
        self.last_signature = ""
        self.last_active_seen_at = 0.0
        self.active_messages = 0

    def should_emit(self, active: bool, signature: str) -> bool:
        now = time.monotonic()
        if not active:
            self.active_messages = 0
            if self.last_active and self.inactive_grace_seconds > 0:
                inactive_for = now - self.last_active_seen_at
                if inactive_for < self.inactive_grace_seconds:
                    return False
            self.last_active = False
            self.last_signature = signature
            return False
        self.last_active_seen_at = now
        self.active_messages += 1
        if not self.last_active and self.active_messages < self.min_active_messages:
            self.last_signature = signature
            return False
        changed = self.emit_on_change and signature != self.last_signature
        entered = active and not self.last_active
        expired = self.repeat_while_active and (now - self.last_emit_at) >= self.throttle_seconds
        if entered or changed or expired:
            self.last_emit_at = now
            self.last_active = active
            self.last_signature = signature
            return True
        return False


class EndpointIngress:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.endpoint = config["endpoint"]
        self.transport = config["transport"]
        self.preview_config = config.get("preview", {})
        self.frame_config = config.get("frame", {})
        self.events = config.get("events", [])
        self.fabric = FabricClient(config.get("fabric", {}))
        self.preview = PreviewSink(self.preview_config, self.endpoint)
        self.gates = {
            route.get("id", str(idx)): EventGate(
                float(route.get("throttle_seconds", 30.0)),
                inactive_grace_seconds=float(route.get("inactive_grace_seconds", 0.0)),
                emit_on_change=bool(route.get("emit_on_change", True)),
                repeat_while_active=bool(route.get("repeat_while_active", True)),
                min_active_messages=int(route.get("min_active_messages", 1)),
            )
            for idx, route in enumerate(self.events)
        }
        self._last_serial_idle_log = 0.0
        self._last_serial_bytes_log = 0.0
        self._last_message_log = 0.0
        self.pending_frame_events: list[dict[str, Any]] = []

    def run(self) -> None:
        if self.preview.enabled:
            host = str(self.preview_config.get("host", "0.0.0.0"))
            port = int(self.preview_config.get("port", 8088))
            threading.Thread(target=self.preview.serve, args=(host, port), daemon=True).start()
            print(f"Endpoint preview: http://127.0.0.1:{port}/preview.html", flush=True)

        transport_type = self.transport.get("type")
        if transport_type == "serial_json_lines":
            serial_port = str(self.transport.get("port", "/dev/ttyUSB0"))
            baud = int(self.transport.get("baud", 115200))
            self.endpoint["address"] = f"{serial_port}@{baud}"
            self.fabric.register(self.endpoint)
            self._serve_serial_json_lines(serial_port, baud)
            return

        listen_host = str(self.transport.get("host", "0.0.0.0"))
        listen_port = int(self.transport.get("port", 3333))
        self.endpoint["address"] = f"{listen_host}:{listen_port}"
        self.fabric.register(self.endpoint)
        if transport_type != "tcp_json_lines":
            raise ValueError(f"unsupported transport type: {transport_type}")
        self._serve_tcp_json_lines(listen_host, listen_port)

    def _serve_tcp_json_lines(self, host: str, port: int) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind((host, port))
            server.listen(4)
            print(f"Endpoint ingress listening on {host}:{port} for {self.endpoint['id']}", flush=True)
            while True:
                conn, addr = server.accept()
                threading.Thread(
                    target=self._handle_tcp_client,
                    args=(conn, addr),
                    daemon=True,
                    name=f"camera-ingress-{addr[0]}:{addr[1]}",
                ).start()

    def _handle_tcp_client(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        with conn:
            idle_timeout = float(self.transport.get("idle_timeout_seconds", 45.0))
            if idle_timeout > 0:
                conn.settimeout(idle_timeout)
            else:
                conn.settimeout(None)
            print(f"[{now_iso()}] endpoint connected from {addr}", flush=True)
            self.preview.set_meta(connection="online", peer=str(addr))
            buffer = b""
            while True:
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    print(f"[{now_iso()}] endpoint idle timeout from {addr}", flush=True)
                    self.preview.set_meta(connection="offline", idle_peer=str(addr))
                    break
                except (ConnectionResetError, BrokenPipeError, OSError) as exc:
                    print(f"[{now_iso()}] endpoint connection reset from {addr}: {exc}", flush=True)
                    self.preview.set_meta(connection="offline")
                    break
                if not chunk:
                    if buffer.strip():
                        self._handle_line(buffer.decode("utf-8", "replace"))
                    print(f"[{now_iso()}] endpoint disconnected", flush=True)
                    self.preview.set_meta(connection="offline")
                    break
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    self._handle_line(line.decode("utf-8", "replace"))

    def _resolve_serial_port(self, port: str) -> str:
        if any(ch in port for ch in "*?[]"):
            candidates = sorted(glob.glob(port), reverse=True)
            if candidates:
                return candidates[0]
        return port

    def _serve_serial_json_lines(self, port: str, baud: int) -> None:
        active_port = self._resolve_serial_port(port)
        print(f"Endpoint ingress reading {port}@{baud} for {self.endpoint['id']}", flush=True)
        while True:
            active_port = self._resolve_serial_port(port)
            print(f"[{now_iso()}] serial selected: {active_port}", flush=True)
            subprocess.run(
                ["stty", "-F", active_port, str(baud), "raw", "-echo", "-icanon", "min", "0", "time", "10"],
                check=False,
            )
            self.preview.set_meta(connection="serial", peer=active_port)
            try:
                with open(active_port, "r+b", buffering=0) as serial_file:
                    try:
                        bits = termios.TIOCM_DTR | termios.TIOCM_RTS
                        fcntl.ioctl(serial_file.fileno(), termios.TIOCMBIS, struct.pack("I", bits))
                        print(f"[{now_iso()}] serial control lines set: DTR RTS", flush=True)
                    except OSError as exc:
                        print(f"[{now_iso()}] serial control line setup skipped: {exc}", flush=True)
                    buffer = b""
                    while True:
                        chunk = serial_file.read(4096)
                        if not chunk:
                            now = time.time()
                            if now - self._last_serial_idle_log > 10.0:
                                print(f"[{now_iso()}] serial idle on {active_port}", flush=True)
                                self._last_serial_idle_log = now
                            time.sleep(0.05)
                            continue
                        now = time.time()
                        if now - self._last_serial_bytes_log > 5.0:
                            print(f"[{now_iso()}] serial read {len(chunk)} bytes from {active_port}", flush=True)
                            self._last_serial_bytes_log = now
                        buffer += chunk
                        while b"\n" in buffer:
                            line, buffer = buffer.split(b"\n", 1)
                            self._handle_line(line.decode("utf-8", "replace").strip())
            except OSError as exc:
                print(f"[{now_iso()}] serial unavailable: {exc}; retrying", flush=True)
                self.preview.set_meta(connection="offline", error=str(exc))
                time.sleep(2.0)

    def _handle_line(self, line: str) -> None:
        text = line.strip()
        if not text:
            return
        parsed_any = False
        pos = 0
        decoder = json.JSONDecoder()
        while pos < len(text):
            start = text.find("{", pos)
            if start < 0:
                break
            try:
                message, end = decoder.raw_decode(text[start:])
            except json.JSONDecodeError:
                if not parsed_any:
                    print(line, flush=True)
                return
            if isinstance(message, dict):
                self._handle_message(message)
                parsed_any = True
            pos = start + end
        if not parsed_any:
            print(line, flush=True)

    def _handle_message(self, message: dict[str, Any]) -> None:
        try:
            frame_for_log = message.get("frame")
        except AttributeError:
            return
        now = time.time()
        if now - self._last_message_log > 5.0:
            print(
                f"[{now_iso()}] message type={message.get('type')} frame={frame_for_log} objects={message.get('objects')}",
                flush=True,
            )
            self._last_message_log = now
        is_frame_chunk = self._matches_frame_message(message)
        completed_frame = self._maybe_handle_frame(message)
        if is_frame_chunk and completed_frame is None:
            # A chunked frame is one observation, not N observations.  Route it
            # only after the assembler has committed the complete evidence.
            return
        completed_frame_path = completed_frame[1] if completed_frame is not None else None
        for route in self.events:
            self._maybe_emit_route(route, message, completed_frame_path)

    def _matches_frame_message(self, message: dict[str, Any]) -> bool:
        if not self.frame_config.get("enabled", False):
            return False
        match = self.frame_config.get("match", {})
        return all(message.get(key) == value for key, value in match.items())

    def _maybe_handle_frame(self, message: dict[str, Any]) -> None:
        if not self.frame_config.get("enabled", False):
            return None
        match = self.frame_config.get("match", {})
        if any(message.get(key) != value for key, value in match.items()):
            return None
        if self.frame_config.get("format") == "gray8_hex_chunks":
            return self.preview.accept_gray8_chunk(message, self.frame_config)
        return None

    def _maybe_emit_route(self, route: dict[str, Any], message: dict[str, Any],
                          completed_frame_path: Path | None = None) -> None:
        match = route.get("match", {})
        if any(message.get(key) != value for key, value in match.get("equals", {}).items()):
            return
        active = self._is_active(route.get("active_when", {}), message)
        signature = self._signature(route, message)
        gate = self.gates[route.get("id")]
        if not gate.should_emit(active, signature):
            self._update_preview_state(route, message)
            return
        frame = int(message.get("frame", 0) or 0)
        frame_path = completed_frame_path or self.preview.event_frame_path(frame)
        if frame_path is None and bool(route.get("defer_until_frame", True)):
            self._defer_until_frame(route, message)
            self._update_preview_state(route, message)
            return
        self._emit_route_now(route, message, frame_path, "endpoint_bound_frame" if frame_path else "")

    def _emit_route_now(self, route: dict[str, Any], message: dict[str, Any],
                        frame_path: Path | None = None, frame_source: str = "") -> None:
        fabric_event = route["fabric_event"]
        context = {"message": message, "endpoint": self.endpoint}
        payload = resolve_value(fabric_event.get("payload", {}), context)
        payload = self._apply_severity(route, message, payload)
        if frame_path is not None:
            payload.setdefault("frame_path", str(frame_path))
            payload.setdefault("frame_source", frame_source or "endpoint_bound_frame")
        payload.setdefault("observed_at", now_iso())
        payload.setdefault("endpoint_id", self.endpoint["id"])
        result = self.fabric.emit(
            str(fabric_event.get("type", "environment.alert")),
            str(resolve_value(fabric_event.get("source", "$endpoint.id"), context)),
            payload,
        )
        self.preview.set_meta(last_event=payload.get("summary"), last_route_status=result.get("ok", result.get("status")))

    def _defer_until_frame(self, route: dict[str, Any], message: dict[str, Any]) -> None:
        try:
            frame = int(message.get("frame", 0) or 0)
        except (TypeError, ValueError):
            frame = 0
        if frame <= 0:
            return
        route_id = route.get("id", "")
        self.pending_frame_events = [
            item for item in self.pending_frame_events
            if not (item.get("route_id") == route_id and item.get("frame") == frame)
        ]
        self.pending_frame_events.append({
            "route_id": route_id,
            "route": route,
            "message": dict(message),
            "frame": frame,
            "created_at": time.time(),
        })
        self.pending_frame_events = self.pending_frame_events[-8:]
        print(f"[{now_iso()}] deferred event route={route_id} frame={frame} waiting for evidence frame", flush=True)

    def _emit_pending_frame_events(self, frame: int, frame_path: Path) -> None:
        keep: list[dict[str, Any]] = []
        now = time.time()
        for item in self.pending_frame_events:
            event_frame = int(item.get("frame", 0) or 0)
            if frame == event_frame:
                print(
                    f"[{now_iso()}] emitting deferred event route={item.get('route_id')} "
                    f"event_frame={event_frame} evidence_frame={frame}",
                    flush=True,
                )
                self._emit_route_now(item["route"], item["message"], frame_path, "same_frame_evidence")
                continue
            if frame > event_frame or now - float(item.get("created_at", now)) > 12.0:
                print(f"[{now_iso()}] dropped stale deferred event route={item.get('route_id')} frame={event_frame}", flush=True)
                continue
            keep.append(item)
        self.pending_frame_events = keep

    def _is_active(self, condition: dict[str, Any], message: dict[str, Any]) -> bool:
        min_field = condition.get("min_field")
        if min_field:
            field = min_field["field"]
            if float(message.get(field, 0) or 0) < float(min_field.get("value", 1)):
                return False
        not_contains = condition.get("not_contains", [])
        for item in not_contains:
            if str(item.get("value", "")).upper() in str(message.get(item.get("field", ""), "")).upper():
                return False
        contains_any = condition.get("contains_any", [])
        if contains_any:
            return any(str(item.get("value", "")).upper() in str(message.get(item.get("field", ""), "")).upper() for item in contains_any)
        return True

    def _signature(self, route: dict[str, Any], message: dict[str, Any]) -> str:
        fields = route.get("signature_fields") or ["type", "state", "objects"]
        return "|".join(str(message.get(field, "")) for field in fields)

    def _apply_severity(self, route: dict[str, Any], message: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        severity = route.get("severity", {})
        if isinstance(severity, dict):
            payload["severity"] = severity.get("default", payload.get("severity", "info"))
            for rule in severity.get("rules", []):
                when = rule.get("when", {})
                if self._is_active(when, message):
                    payload["severity"] = rule.get("value", payload["severity"])
        return payload

    def _update_preview_state(self, route: dict[str, Any], message: dict[str, Any]) -> None:
        state_field = route.get("preview_state_field")
        if state_field:
            self.preview.set_meta(
                state=message.get(state_field),
                frame=message.get("frame"),
                objects=message.get("objects"),
            )


def load_config(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        if path.suffix.lower() == ".json":
            return json.load(fh)
        return yaml.safe_load(fh)


def main() -> int:
    parser = argparse.ArgumentParser(description="UAgentOS declarative endpoint ingress")
    parser.add_argument("--config", required=True, help="YAML/JSON endpoint ingress declaration")
    args = parser.parse_args()
    EndpointIngress(load_config(Path(args.config))).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
