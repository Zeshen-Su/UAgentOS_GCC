#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import queue
import sys
import time
import yaml
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlparse

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.device_fabric.module import DeviceFabricModule
from modules.device_fabric.adapters.windows import assume_windows_audio_prepared


HEARTBEAT_SECONDS = 15


def build_fabric(args) -> DeviceFabricModule:
    system_path = PROJECT_ROOT / "config" / "system.yaml"
    system_config = yaml.safe_load(system_path.read_text(encoding="utf-8")) if system_path.exists() else {}
    device_config = ((system_config or {}).get("config") or {}).get("device_fabric") or {}
    module = DeviceFabricModule(config={
        **device_config,
        "project_root": str(PROJECT_ROOT),
        "data_dir": str(args.data_dir),
        "workflows_dir": str(args.workflows_dir),
        "event_routes": str(args.event_routes),
        "virtual_devices": args.virtual_devices,
    })
    module.initialize(None)
    assume_windows_audio_prepared(str(device_config.get("preferred_audio_endpoint") or ""))
    if args.scan_on_start:
        module.scan(include_ble=False)
    return module


def read_jsonl(path: Path, limit: int = 50) -> list[dict]:
    if not path.exists():
        return []
    items = []
    for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            items.append(json.loads(line))
        except Exception:
            continue
    return items


def safe_name(value: str, default: str = "owner") -> str:
    return "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in value) or default


class NotificationBroker:
    """In-process delivery broker for live human/device notification endpoints.

    Durable storage still belongs to the Device Fabric notification outbox. This
    broker only represents active delivery sessions, such as a phone companion
    app, browser shell, desktop tray, or future QQ/mobile push adapter.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._subscribers: dict[str, list[queue.Queue[dict]]] = {}

    def subscribe(self, recipient: str) -> queue.Queue[dict]:
        q: queue.Queue[dict] = queue.Queue(maxsize=100)
        with self._lock:
            self._subscribers.setdefault(recipient, []).append(q)
        return q

    def unsubscribe(self, recipient: str, q: queue.Queue[dict]) -> None:
        with self._lock:
            queues = self._subscribers.get(recipient, [])
            if q in queues:
                queues.remove(q)
            if not queues and recipient in self._subscribers:
                del self._subscribers[recipient]

    def publish(self, notification: dict) -> None:
        recipient = str(notification.get("recipient") or "owner")
        with self._lock:
            targets = list(self._subscribers.get(recipient, [])) + list(self._subscribers.get("*", []))
        for q in targets:
            try:
                q.put_nowait(notification)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(notification)
                except Exception:
                    pass


def notifications_from_route_result(result: dict) -> list[dict]:
    notifications: list[dict] = []
    for action in result.get("actions", []) or []:
        action_result = action.get("result", {}) or {}
        payload = action_result.get("payload")
        if isinstance(payload, dict) and payload.get("recipient") and (payload.get("message") or payload.get("title")):
            notifications.append(payload)
    return notifications


class FabricBridgeHandler(BaseHTTPRequestHandler):
    fabric: DeviceFabricModule
    data_dir: Path
    broker: NotificationBroker

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - - [%s] %s\n" % (self.address_string(), self.log_date_time_string(), fmt % args))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self._html(self._page())
            return
        if parsed.path == "/api/devices":
            self._json(self.fabric.list_devices())
            return
        if parsed.path == "/api/notifications":
            query = parse_qs(parsed.query)
            recipient = query.get("recipient", ["owner"])[0]
            limit = int(query.get("limit", ["50"])[0])
            path = self.data_dir / "notifications" / f"{safe_name(recipient)}.jsonl"
            self._json({"recipient": recipient, "notifications": read_jsonl(path, limit=limit)})
            return
        if parsed.path == "/api/notifications/stream":
            query = parse_qs(parsed.query)
            recipient = query.get("recipient", ["owner"])[0]
            replay = int(query.get("replay", ["10"])[0])
            self._notification_stream(recipient, replay=replay)
            return
        self.send_error(404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            payload = self._read_json()
            if parsed.path == "/api/devices/register":
                record = payload.get("record", payload)
                result = self.fabric.register_manual(record)
                self._json({"ok": True, "registry": result})
                return
            if parsed.path == "/api/events":
                event_type = payload.get("type") or payload.get("event_type") or "environment.alert"
                source = payload.get("source") or "endpoint:unknown"
                event_payload = payload.get("payload") or {k: v for k, v in payload.items() if k not in {"type", "event_type", "source"}}
                result = self.fabric.emit_event(event_type, source, event_payload)
                delivered = self._publish_route_notifications(result)
                self._json({"ok": True, "delivered_live": delivered, "result": result})
                return
            if parsed.path == "/api/demo/vision_alert":
                result = self.fabric.emit_event("environment.vision.detection", "demo:camera_endpoint", {
                    "severity": payload.get("severity", "warning"),
                    "summary": payload.get("summary", "Demo vision endpoint reported an event"),
                    "detections": payload.get("detections", [{"label": "person", "confidence": 0.91}]),
                    "recipient": payload.get("recipient", "owner"),
                })
                delivered = self._publish_route_notifications(result)
                self._json({"ok": True, "delivered_live": delivered, "result": result})
                return
            if parsed.path == "/api/notifications/push":
                notification = payload.get("notification", payload)
                self.broker.publish(notification)
                self._json({"ok": True, "delivered_live": 1, "notification": notification})
                return
        except Exception as exc:
            self._json({"ok": False, "error": str(exc)}, status=500)
            return
        self.send_error(404)

    def _publish_route_notifications(self, result: dict) -> int:
        notifications = notifications_from_route_result(result)
        for notification in notifications:
            self.broker.publish(notification)
        return len(notifications)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length) if length else b"{}"
        return json.loads(body.decode("utf-8") or "{}")

    def _json(self, payload: dict, status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _html(self, body: str) -> None:
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_sse(self, event: str, data: dict) -> None:
        raw = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")
        self.wfile.write(raw)
        self.wfile.flush()

    def _notification_stream(self, recipient: str, replay: int = 10) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        q = self.broker.subscribe(recipient)
        try:
            path = self.data_dir / "notifications" / f"{safe_name(recipient)}.jsonl"
            for notification in read_jsonl(path, limit=max(replay, 0)):
                self._send_sse("notification", notification)
            self._send_sse("ready", {"recipient": recipient, "mode": "uagentos_push_stream"})
            while True:
                try:
                    notification = q.get(timeout=HEARTBEAT_SECONDS)
                    self._send_sse("notification", notification)
                except queue.Empty:
                    self._send_sse("heartbeat", {"ts": int(time.time())})
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.broker.unsubscribe(recipient, q)

    def _page(self) -> str:
        return """<!doctype html>
<html><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">
<title>UAgentOS Companion Endpoint</title>
<style>
body{font-family:system-ui,sans-serif;margin:20px;line-height:1.45;color:#172033;background:#f7f8fb}
button,input{font-size:16px;padding:10px;margin:6px 0;width:100%;box-sizing:border-box;border:1px solid #aeb8c8;border-radius:6px;background:white}
button{background:#172033;color:white;border-color:#172033}.card{background:white;border:1px solid #d8dee8;border-radius:8px;padding:14px;margin:12px 0}
pre{white-space:pre-wrap;background:#f1f3f7;padding:10px;border-radius:6px;max-height:280px;overflow:auto}.pill{display:inline-block;padding:2px 8px;border-radius:999px;background:#e5f4ef;color:#136246;font-size:13px}
</style></head><body>
<h2>UAgentOS Companion Endpoint <span class=\"pill\">paired channel</span></h2>
<div class=\"card\">
<label>Endpoint ID</label><input id=\"deviceId\">
<label>Endpoint name</label><input id=\"deviceName\" value=\"Mobile companion endpoint\">
<label>Recipient</label><input id=\"recipient\" value=\"owner\">
<button onclick=\"pairEndpoint()\">Pair / refresh endpoint channel</button>
<button onclick=\"enableNotifications()\">Enable phone notification permission</button>
<button onclick=\"demoAlert()\">Trigger demo endpoint event</button>
</div>
<div class=\"card\"><b>Channel status</b><pre id=\"status\">not paired</pre></div>
<div class=\"card\"><b>Delivered by UAgentOS</b><pre id=\"notes\"></pre></div>
<script>
const statusBox=document.getElementById('status');
const notesBox=document.getElementById('notes');
let source=null;
function defaultId(){let id=localStorage.getItem('uagentos_endpoint_id');if(!id){id='endpoint:'+Math.random().toString(36).slice(2,10);localStorage.setItem('uagentos_endpoint_id',id)}return id}
deviceId.value=defaultId();
function show(x){statusBox.textContent=typeof x==='string'?x:JSON.stringify(x,null,2)}
function render(note){
  const lines=[new Date().toLocaleTimeString(), note.title||'UAgentOS', note.message||'', 'source: '+(note.source||''), 'severity: '+(note.severity||'info')].filter(Boolean).join('\\n');
  notesBox.textContent=lines+'\\n\\n'+notesBox.textContent;
  if(navigator.vibrate) navigator.vibrate([90,40,90]);
  try{if(Notification.permission==='granted') new Notification(note.title||'UAgentOS', {body:note.message||'', tag:note.id||undefined})}catch(e){}
}
async function enableNotifications(){
  if(!('Notification' in window)){show('This browser does not expose Notification API. The live channel still works.');return}
  const p=await Notification.requestPermission();show('notification permission: '+p);
}
async function pairEndpoint(){
  const record={id:deviceId.value,name:deviceName.value,kind:'human_interface',transport:'push_stream',status:'online',capabilities:['communication.notification.receive','communication.notification.stream','device.state.observe'],metadata:{roles:['human_interface','notification_endpoint'],recipient:recipient.value,userAgent:navigator.userAgent}};
  const r=await fetch('/api/devices/register',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(record)});
  const j=await r.json();
  show({paired:true,endpoint:record.id,stream:'opening',registry:j.registry?.updated_at});
  openStream();
}
function openStream(){
  if(source) source.close();
  source=new EventSource('/api/notifications/stream?recipient='+encodeURIComponent(recipient.value)+'&replay=10');
  source.addEventListener('ready', e=>show({paired:true,stream:'ready',detail:JSON.parse(e.data)}));
  source.addEventListener('notification', e=>render(JSON.parse(e.data)));
  source.addEventListener('heartbeat', e=>{});
  source.onerror=()=>show({paired:true,stream:'reconnecting'});
}
async function demoAlert(){
  const r=await fetch('/api/demo/vision_alert',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({recipient:recipient.value,summary:'demo camera endpoint reported a warning event'})});
  show(await r.json());
}
pairEndpoint();
</script>
</body></html>"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Run UAgentOS generic Device Fabric bridge")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--data-dir", default=str(PROJECT_ROOT / "data" / "device_fabric"))
    parser.add_argument("--workflows-dir", default=str(PROJECT_ROOT / "config" / "workflows"))
    parser.add_argument("--event-routes", default=str(PROJECT_ROOT / "config" / "device_fabric" / "event_routes.yaml"))
    parser.add_argument("--virtual-devices", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--scan-on-start", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()

    fabric = build_fabric(args)
    handler = FabricBridgeHandler
    handler.fabric = fabric
    handler.data_dir = Path(args.data_dir)
    handler.broker = NotificationBroker()
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print(f"UAgentOS Device Fabric bridge listening on http://{args.host}:{args.port}")
    print("Human-interface endpoints pair once, then UAgentOS delivers notifications over the live channel.")
    print("Vision endpoint POST example: /api/events with type=environment.vision.detection")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping bridge")


if __name__ == "__main__":
    main()
