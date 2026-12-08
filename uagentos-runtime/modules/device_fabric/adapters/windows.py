from __future__ import annotations

import base64
from datetime import datetime
import json
import queue
import threading
import time
from pathlib import Path

from modules.device_fabric.adapters.base import DeviceRecord, DiscoveryAdapter
from modules.device_fabric.adapters.process import run_json, run_text
from modules.device_fabric.contracts import ActionResult, FabricAction, ProtocolAdapter


class _WindowsSpeechQueue:
    """Serialize Windows SAPI speech without blocking Fabric event routing."""

    def __init__(self) -> None:
        self._queue: queue.Queue[dict[str, object]] = queue.Queue(maxsize=16)
        self._active_endpoint = ""
        self._log_path = Path(__file__).resolve().parents[3] / "data" / "device_fabric" / "logs" / "windows_speech_timing.jsonl"
        self._thread = threading.Thread(target=self._run, name="uagentos-windows-speech", daemon=True)
        self._thread.start()

    def _log(self, phase: str, item: dict[str, object], **extra: object) -> None:
        record = {
            "observed_at": datetime.now().isoformat(timespec="milliseconds"),
            "phase": phase,
            "event_id": str(item.get("event_id") or ""),
            "endpoint_ref": str(item.get("endpoint_ref") or ""),
            "queue_size": self._queue.qsize(),
            **extra,
        }
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def enqueue(self, item: dict[str, object]) -> dict[str, object]:
        item = {**item, "enqueued_monotonic": time.monotonic()}
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            self._queue.put_nowait(item)
        self._log("queued", item)
        return {"queued": True, "queue_size": self._queue.qsize()}

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            try:
                started = time.monotonic()
                queue_ms = int((started - float(item.get("enqueued_monotonic") or started)) * 1000)
                endpoint_ref = str(item.get("endpoint_ref") or "").strip()
                self._log("dequeued", item, queue_wait_ms=queue_ms)
                route_started = time.monotonic()
                route_cached = bool(endpoint_ref and endpoint_ref == self._active_endpoint)
                route_result = None
                if endpoint_ref and not route_cached:
                    route_result, _ = _set_default_windows_audio(endpoint_ref)
                    if isinstance(route_result, dict) and route_result.get("ok") is not False:
                        self._active_endpoint = endpoint_ref
                route_ms = int((time.monotonic() - route_started) * 1000)
                self._log("speech_started", item, queue_wait_ms=queue_ms, audio_route_ms=route_ms,
                          route_cached=route_cached)
                speech_started = time.monotonic()
                result, error = _speak_windows_sapi(
                    str(item.get("text") or ""),
                    int(item.get("volume") or 90),
                    int(item.get("rate") or 0),
                    str(item.get("voice") or ""),
                )
                self._log(
                    "speech_finished",
                    item,
                    queue_wait_ms=queue_ms,
                    audio_route_ms=route_ms,
                    speech_ms=int((time.monotonic() - speech_started) * 1000),
                    ok=bool(result) and not error,
                    error=error,
                )
            except Exception as exc:
                self._log("speech_failed", item, error=str(exc))
            finally:
                self._queue.task_done()


_SPEECH_QUEUE: _WindowsSpeechQueue | None = None


def _speech_queue() -> _WindowsSpeechQueue:
    global _SPEECH_QUEUE
    if _SPEECH_QUEUE is None:
        _SPEECH_QUEUE = _WindowsSpeechQueue()
    return _SPEECH_QUEUE


def prepare_windows_audio(endpoint_ref: str) -> dict[str, object]:
    """Select one configured room speaker when UAgentOS boots.

    Event delivery then writes directly to the prepared output.  The endpoint
    remains configuration data so replacing the speaker does not change the
    router or any Agent policy.
    """
    endpoint_ref = endpoint_ref.strip()
    if not endpoint_ref:
        return {"ok": False, "reason": "missing endpoint reference"}
    started = time.monotonic()
    result, error = _set_default_windows_audio(endpoint_ref)
    ok = isinstance(result, dict) and result.get("ok") is not False and not error
    if ok:
        _speech_queue()._active_endpoint = endpoint_ref
    item: dict[str, object] = {"endpoint_ref": endpoint_ref, "event_id": "boot"}
    _speech_queue()._log(
        "route_prepared" if ok else "route_prepare_failed",
        item,
        audio_route_ms=int((time.monotonic() - started) * 1000),
        error=error or (str(result.get("error") or "") if isinstance(result, dict) else ""),
    )
    return {"ok": ok, "endpoint_ref": endpoint_ref, "result": result, "error": error}


def assume_windows_audio_prepared(endpoint_ref: str) -> None:
    """Reuse the machine-global endpoint selected by the UAgentOS daemon."""
    endpoint_ref = endpoint_ref.strip()
    if not endpoint_ref:
        return
    speech = _speech_queue()
    speech._active_endpoint = endpoint_ref
    speech._log("route_assumed_prepared", {
        "endpoint_ref": endpoint_ref,
        "event_id": "fabric_boot",
    })


def _speak_windows_sapi(text: str, volume: int, rate: int, voice: str) -> tuple[dict | None, str]:
    voice_line = f"$speaker.SelectVoice({json.dumps(voice, ensure_ascii=False)})" if voice else ""
    script = f"""
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
Add-Type -AssemblyName System.Speech
$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer
$speaker.Volume = {volume}
$speaker.Rate = {rate}
{voice_line}
$speaker.SetOutputToDefaultAudioDevice()
$speaker.Speak({json.dumps(text, ensure_ascii=False)})
[ordered]@{{
  ok = $true
  routed_to = 'windows_default_audio_output'
  text = {json.dumps(text, ensure_ascii=False)}
  voice = {json.dumps(voice, ensure_ascii=False)}
}} | ConvertTo-Json -Depth 4
"""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    return run_json(["powershell.exe", "-NoProfile", "-EncodedCommand", encoded], timeout=30)


def _set_default_windows_audio(endpoint_ref: str) -> tuple[dict | None, str]:
    if not endpoint_ref:
        return {"ok": None, "reason": "no endpoint reference"}, ""
    script = """
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$ErrorActionPreference = "Stop"
$EndpointRef = %s

try {
  $endpoint = Get-PnpDevice -Class AudioEndpoint | Where-Object {
    $_.InstanceId -eq $EndpointRef -or
    $_.FriendlyName -eq $EndpointRef -or
    $_.FriendlyName -like "*$EndpointRef*"
  } | Select-Object -First 1

  if (-not $endpoint) {
    [ordered]@{
      ok = $false
      error = "audio endpoint not found"
      endpoint_ref = $EndpointRef
    } | ConvertTo-Json -Depth 4
    exit 0
  }

  $source = @"
using System;
using System.Runtime.InteropServices;

namespace UAgentOSAudio {
  public enum ERole {
    eConsole = 0,
    eMultimedia = 1,
    eCommunications = 2
  }

  [ComImport]
  [Guid("f8679f50-850a-41cf-9c72-430f290290c8")]
  [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  public interface IPolicyConfig {
    int GetMixFormat([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, IntPtr ppFormat);
    int GetDeviceFormat([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, int bDefault, IntPtr ppFormat);
    int ResetDeviceFormat([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName);
    int SetDeviceFormat([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, IntPtr pEndpointFormat, IntPtr pMixFormat);
    int GetProcessingPeriod([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, int bDefault, IntPtr pmftDefaultPeriod, IntPtr pmftMinimumPeriod);
    int SetProcessingPeriod([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, IntPtr pmftPeriod);
    int GetShareMode([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, IntPtr pMode);
    int SetShareMode([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, IntPtr mode);
    int GetPropertyValue([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, IntPtr key, IntPtr pv);
    int SetPropertyValue([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, IntPtr key, IntPtr pv);
    int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, ERole role);
    int SetEndpointVisibility([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, int bVisible);
  }

  [ComImport]
  [Guid("870af99c-171d-4f9e-af0d-e63df40c2bc9")]
  public class PolicyConfigClient {}

  public class AudioPolicy {
    public static int SetDefault(string endpointId) {
      IPolicyConfig config = (IPolicyConfig)new PolicyConfigClient();
      int rc = 0;
      rc |= config.SetDefaultEndpoint(endpointId, ERole.eConsole);
      rc |= config.SetDefaultEndpoint(endpointId, ERole.eMultimedia);
      rc |= config.SetDefaultEndpoint(endpointId, ERole.eCommunications);
      return rc;
    }
  }
}
"@

  Add-Type -TypeDefinition $source -ErrorAction SilentlyContinue
  $coreAudioId = $endpoint.InstanceId -replace '^SWD\\\\MMDEVAPI\\\\', ''
  $rc = [UAgentOSAudio.AudioPolicy]::SetDefault($coreAudioId)

  [ordered]@{
    ok = ($rc -eq 0)
    rc = $rc
    endpoint = $endpoint.FriendlyName
    endpoint_id = $endpoint.InstanceId
    coreaudio_id = $coreAudioId
    status = $endpoint.Status
  } | ConvertTo-Json -Depth 6
} catch {
  [ordered]@{
    ok = $false
    endpoint_ref = $EndpointRef
    error = $_.Exception.Message
  } | ConvertTo-Json -Depth 6
}
""" % json.dumps(endpoint_ref, ensure_ascii=False)
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    return run_json(["powershell.exe", "-NoProfile", "-EncodedCommand", encoded], timeout=60)


class WindowsPnpAdapter(DiscoveryAdapter):
    id = "windows_pnp"

    def discover(self) -> list[DeviceRecord]:
        records = self._discover_pnp()
        records.extend(self._discover_xiaomi_pocket_printer())
        return records

    def _discover_pnp(self) -> list[DeviceRecord]:
        ps = (
            "Get-PnpDevice | "
            "Where-Object { $_.FriendlyName -match 'Xiaomi|Mijia|米家|小米|Photo|Printer|打印|照片|Mate|ZETION|USB 打印|USB.*印' } | "
            "Select-Object Status,Class,FriendlyName,InstanceId | ConvertTo-Json -Depth 4"
        )
        data, err = run_json(["powershell.exe", "-NoProfile", "-Command", ps], timeout=25)
        if data is None:
            return [DeviceRecord(
                id="windows_pnp:error",
                name="Windows PnP scan failed",
                kind="diagnostic",
                transport="windows_pnp",
                source=self.id,
                status="error",
                metadata={"error": err},
            )]
        if isinstance(data, dict):
            data = [data]
        records = []
        for item in data:
            instance_id = str(item.get("InstanceId", ""))
            if instance_id.startswith("SWD\\PRINTENUM\\PRINTQUEUES"):
                continue
            name = item.get("FriendlyName") or "Windows PnP device"
            cls = item.get("Class") or "Unknown"
            records.append(DeviceRecord(
                id=f"windows_pnp:{item.get('InstanceId', name)}",
                name=name,
                kind=self._kind(name, cls),
                transport="windows_pnp",
                source=self.id,
                status=str(item.get("Status", "unknown")),
                capabilities=self._capabilities(name, cls),
                metadata=item,
            ))
        return records

    def _discover_xiaomi_pocket_printer(self) -> list[DeviceRecord]:
        ps = r"""
$ErrorActionPreference = 'SilentlyContinue'
$ports = [System.IO.Ports.SerialPort]::GetPortNames()
if ($ports -notcontains 'COM11') {
  @() | ConvertTo-Json -Depth 6
  exit 0
}
$record = [ordered]@{
  FriendlyName = 'Mijia Pocket Printer Pro-53F6'
  Status = 'OK'
  Class = 'Bluetooth'
  InstanceId = 'BTHENUM\DEV_F013C17153F6'
  BluetoothAddress = 'F013C17153F6'
  SerialPort = 'COM11'
  SerialName = 'Bluetooth RFCOMM Serial Port (COM11)'
  Transport = 'classic_bluetooth_rfcomm'
  ServiceUuid = '00001101-0000-1000-8000-00805F9B34FB'
  Detection = 'System.IO.Ports.SerialPort.GetPortNames'
}
$record | ConvertTo-Json -Depth 8
"""
        data, err = run_json(["powershell.exe", "-NoProfile", "-Command", ps], timeout=6)
        if data is None:
            return [DeviceRecord(
                id="xiaomi_pocket_printer:error",
                name="Xiaomi pocket printer probe failed",
                kind="diagnostic",
                transport="windows_pnp",
                source=self.id,
                status="error",
                metadata={"error": err},
            )]
        if data == []:
            return []
        if isinstance(data, list):
            data = data[0] if data else {}
        address = str(data.get("BluetoothAddress") or "").upper()
        if len(address) == 12:
            formatted = ":".join(address[i:i + 2] for i in range(0, 12, 2))
        else:
            formatted = address
        port = data.get("SerialPort") or ""
        caps = [
            "windows_visible",
            "xiaomi_candidate",
            "print_candidate",
            "printer.print_image.candidate",
            "bluetooth_classic",
            "rfcomm_spp",
        ]
        if port:
            caps.append("serial_port")
        return [DeviceRecord(
            id=f"xiaomi_pocket_printer:{formatted or port or 'unknown'}",
            name="米家口袋打印机Pro-53F6",
            kind="printer",
            transport="classic_bluetooth_rfcomm",
            source=self.id,
            status=str(data.get("Status") or "unknown"),
            address=formatted,
            capabilities=caps,
            metadata=data,
        )]

    @staticmethod
    def _kind(name: str, cls: str) -> str:
        text = f"{name} {cls}".lower()
        if "xiaomi" in text or "mijia" in text or "小米" in text or "米家" in text:
            return "xiaomi_device"
        if "printer" in text or "print" in text or "打印" in text:
            return "printer"
        if "mate" in text or "zetion" in text:
            return "phone"
        return "device"

    @staticmethod
    def _capabilities(name: str, cls: str) -> list[str]:
        text = f"{name} {cls}".lower()
        caps = ["windows_visible"]
        if "printer" in text or "print" in text or "打印" in text:
            caps.append("print_candidate")
            caps.append("printer.print_image.candidate")
        if "xiaomi" in text or "mijia" in text or "小米" in text or "米家" in text:
            caps.append("xiaomi_candidate")
        return caps


class WindowsBleAdapter(DiscoveryAdapter):
    id = "windows_ble"

    def __init__(self, project_root: Path, seconds: int = 8):
        self.project_root = project_root
        self.seconds = seconds

    def discover(self) -> list[DeviceRecord]:
        script = self.project_root / "tools" / "windows" / "scan_ble.ps1"
        code, stdout, stderr = run_text([
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(script), "-Seconds", str(self.seconds),
        ], timeout=self.seconds + 15)
        if code != 0:
            return [DeviceRecord(
                id="windows_ble:error",
                name="Windows BLE scan failed",
                kind="diagnostic",
                transport="ble",
                source=self.id,
                status="error",
                metadata={"stderr": stderr, "stdout": stdout},
            )]
        try:
            data = json.loads(stdout)
        except Exception as exc:
            return [DeviceRecord(
                id="windows_ble:parse_error",
                name="Windows BLE scan parse error",
                kind="diagnostic",
                transport="ble",
                source=self.id,
                status="error",
                metadata={"error": str(exc), "stdout": stdout[:1000]},
            )]

        records = []
        for item in data.get("devices", []):
            name = item.get("local_name") or f"BLE {item.get('address')}"
            records.append(DeviceRecord(
                id=f"ble:{item.get('address')}",
                name=name,
                kind=self._kind(item),
                transport="ble",
                source=self.id,
                status="advertising",
                address=item.get("address", ""),
                capabilities=self._capabilities(item),
                metadata=item,
            ))
        if not records:
            records.append(DeviceRecord(
                id="windows_ble:none",
                name="No BLE advertisements captured",
                kind="diagnostic",
                transport="ble",
                source=self.id,
                status="missing",
            ))
        return records

    @staticmethod
    def _kind(item: dict) -> str:
        text = json.dumps(item, ensure_ascii=False).lower()
        if any(term in text for term in ["xiaomi", "mijia", "小米", "米家", "photo", "printer"]):
            return "printer"
        if any(term in text for term in ["mate", "zetion", "huawei"]):
            return "phone"
        return "ble_device"

    @staticmethod
    def _capabilities(item: dict) -> list[str]:
        text = json.dumps(item, ensure_ascii=False).lower()
        caps = ["ble_advertisement"]
        if any(term in text for term in ["xiaomi", "mijia", "小米", "米家"]):
            caps.append("xiaomi_candidate")
        if any(term in text for term in ["photo", "printer", "打印", "照片"]):
            caps.append("print_candidate")
        return caps


class WindowsBluetoothAudioAdapter(DiscoveryAdapter, ProtocolAdapter):
    """Discover Windows-paired Bluetooth audio sinks.

    This adapter intentionally models the speaker as a generic audio endpoint.
    It does not assume Xiaomi/Mi Home semantics and does not try to control the
    vendor assistant. Deeper smart-home behavior should live in MIoT, Home
    Assistant, Matter, or BLE-specific adapters.
    """

    id = "windows_bluetooth_audio"

    def discover(self) -> list[DeviceRecord]:
        ps = r"""
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$all = Get-PnpDevice | Select-Object Status,Class,FriendlyName,InstanceId
$audioSinkUuid = '0000110B-0000-1000-8000-00805F9B34FB'
$sinks = $all | Where-Object {
  $_.InstanceId -match 'BTHENUM\\\{0000110B-0000-1000-8000-00805F9B34FB\}'
}
$records = @()
foreach ($sink in $sinks) {
  $address = ''
  if ($sink.InstanceId -match '([0-9A-F]{12})_C') { $address = $Matches[1] }
  if (-not $address -and $sink.InstanceId -match 'DEV_([0-9A-F]{12})') { $address = $Matches[1] }
  $profiles = @($sink)
  if ($address) {
    $profiles = @($all | Where-Object { $_.InstanceId -match $address })
  }
  $device = $profiles | Where-Object { $_.InstanceId -match 'BTHENUM\\DEV_' } | Select-Object -First 1
  $audio = $all | Where-Object {
    $_.Class -eq 'AudioEndpoint' -and (
      $_.FriendlyName -like "*$($sink.FriendlyName)*" -or
      ($device -and $_.FriendlyName -like "*$($device.FriendlyName)*")
    )
  } | Select-Object -First 1
  $name = $sink.FriendlyName
  if ($device -and $device.FriendlyName) { $name = $device.FriendlyName }
  $records += [ordered]@{
    Name = $name
    Status = $sink.Status
    Address = $address
    Transport = 'classic_bluetooth_audio'
    AudioSinkUuid = $audioSinkUuid
    HasAvrcp = [bool]($profiles | Where-Object {
      $_.InstanceId -match '0000110C-0000-1000-8000-00805F9B34FB|0000110E-0000-1000-8000-00805F9B34FB'
    })
    AudioEndpoint = if ($audio) { $audio.FriendlyName } else { '' }
    InstanceId = $sink.InstanceId
    Profiles = @($profiles | ForEach-Object {
      [ordered]@{
        Status = $_.Status
        Class = $_.Class
        FriendlyName = $_.FriendlyName
        InstanceId = $_.InstanceId
      }
    })
  }
}
$records | ConvertTo-Json -Depth 8
"""
        data, err = run_json(["powershell.exe", "-NoProfile", "-Command", ps], timeout=45)
        if data is None:
            return [DeviceRecord(
                id="windows_bluetooth_audio:error",
                name="Windows Bluetooth audio scan failed",
                kind="diagnostic",
                transport="classic_bluetooth_audio",
                source=self.id,
                status="error",
                metadata={"error": err},
            )]
        if isinstance(data, dict):
            data = [data]
        records: list[DeviceRecord] = []
        for item in data:
            address = str(item.get("Address") or "").upper()
            formatted = ":".join(address[i:i + 2] for i in range(0, 12, 2)) if len(address) == 12 else address
            name = item.get("Name") or item.get("AudioEndpoint") or f"Bluetooth audio {formatted}"
            role_meta = self._audio_role_metadata(str(name), str(item.get("AudioEndpoint") or ""))
            caps = ["communication.audio.speak", "media.audio.play", "device.state.observe"]
            if item.get("HasAvrcp"):
                caps.extend(["media.playback.control", "media.volume.set"])
            records.append(DeviceRecord(
                id=f"bluetooth_audio:{formatted or item.get('InstanceId', 'unknown')}",
                name=str(name),
                kind="audio_sink",
                transport="classic_bluetooth_audio",
                source=self.id,
                status=str(item.get("Status") or "unknown"),
                address=formatted,
                capabilities=caps,
                metadata={
                    **item,
                    **role_meta,
                    "note": "speech is routed through the current Windows default audio output unless endpoint routing is configured",
                },
            ))
        if not records:
            records.append(DeviceRecord(
                id="windows_bluetooth_audio:none",
                name="No paired Bluetooth audio sink found",
                kind="diagnostic",
                transport="classic_bluetooth_audio",
                source=self.id,
                status="missing",
            ))
        return records

    def can_invoke(self, action: FabricAction) -> bool:
        return (
            action.device_id.startswith("bluetooth_audio:")
            and action.capability == "communication.audio.speak"
            and action.action == "speak"
        )

    @staticmethod
    def _audio_role_metadata(name: str, endpoint: str) -> dict:
        text = f"{name} {endpoint}".lower()
        headphone_terms = [
            "earbud",
            "earphone",
            "headphone",
            "headset",
            "freebuds",
            "freeclip",
            "openrun",
            "shokz",
            "耳机",
            "耳麦",
        ]
        room_speaker_terms = [
            "speaker",
            "soundbar",
            "audio speaker",
            "小米智能音箱",
            "智能音箱",
            "音箱",
            "扬声器",
            "小爱",
        ]
        if any(term in text for term in headphone_terms):
            return {
                "roles": ["headphones", "audio_output", "human_interface"],
                "audio_role": "personal_headphones",
                "priority": -20,
            }
        if any(term in text for term in room_speaker_terms):
            return {
                "roles": ["speaker", "room_speaker", "audio_output", "human_interface"],
                "audio_role": "room_speaker",
                "priority": 80,
            }
        return {
            "roles": ["speaker", "audio_output", "human_interface"],
            "audio_role": "generic_audio_sink",
            "priority": 0,
        }

    def invoke(self, action: FabricAction) -> ActionResult:
        text = str(action.payload.get("text") or action.payload.get("message") or "").strip()
        if not text:
            return ActionResult(False, action.device_id, action.capability, action.action, "missing_text")
        volume = int(action.payload.get("volume", 90))
        rate = int(action.payload.get("rate", 0))
        voice = str(action.payload.get("voice") or "").strip()
        volume = max(0, min(100, volume))
        rate = max(-10, min(10, rate))
        target_device = action.payload.get("_target_device") if isinstance(action.payload.get("_target_device"), dict) else {}
        target_metadata = target_device.get("metadata", {}) if isinstance(target_device.get("metadata"), dict) else {}
        endpoint_ref = str(
            action.payload.get("audio_endpoint")
            or target_metadata.get("AudioEndpoint")
            or target_device.get("name")
            or ""
        ).strip()
        async_mode = bool(
            action.payload.get("async")
            or action.payload.get("queued")
            or action.payload.get("nonblocking")
        )
        if async_mode:
            queued = _speech_queue().enqueue({
                "text": text,
                "volume": volume,
                "rate": rate,
                "voice": voice,
                "endpoint_ref": endpoint_ref,
                "event_id": str(action.payload.get("event_id") or action.payload.get("trace_id") or ""),
            })
            return ActionResult(True, action.device_id, action.capability, action.action, "queued", {
                "text": text,
                "volume": volume,
                "rate": rate,
                "voice": voice,
                "target_audio_endpoint": endpoint_ref,
                "windows_result": queued,
                "speak_mode": "async",
                "routing_note": "Speech was queued so Device Fabric event routing does not block on Windows audio or Bluetooth state.",
            })
        audio_route = None
        if endpoint_ref:
            audio_route, route_error = _set_default_windows_audio(endpoint_ref)
            if audio_route is None:
                audio_route = {"ok": False, "error": route_error}
            if audio_route.get("ok") is False:
                return ActionResult(False, action.device_id, action.capability, action.action, "audio_route_failed", {
                    "text": text,
                    "volume": volume,
                    "rate": rate,
                    "voice": voice,
                    "target_audio_endpoint": endpoint_ref,
                    "audio_route": audio_route,
                }, error=str(audio_route.get("error") or "failed to set default audio endpoint"))
        data, err = _speak_windows_sapi(text, volume, rate, voice)
        if data is None:
            return ActionResult(False, action.device_id, action.capability, action.action, "speak_failed", {
                "text": text,
                "volume": volume,
                "rate": rate,
                "voice": voice,
            }, error=err)
        return ActionResult(True, action.device_id, action.capability, action.action, "spoken", {
            "text": text,
            "volume": volume,
            "rate": rate,
            "voice": voice,
            "target_audio_endpoint": endpoint_ref,
            "audio_route": audio_route,
            "windows_result": data,
            "speak_mode": "sync",
            "routing_note": "Windows SAPI spoke after Device Fabric selected the target Windows audio endpoint.",
        })
