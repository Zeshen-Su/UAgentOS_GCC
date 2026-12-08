#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import fcntl
import hashlib
import io
import json
import mimetypes
import os
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from PIL import Image, ImageOps


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def image_data_url(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "image/png"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def normalized_reference_data_url(path: Path, size: int = 96) -> str:
    """Approximate an edge-camera view without replacing the source reference."""
    with Image.open(path) as image:
        image = ImageOps.fit(image.convert("L"), (size, size), method=Image.Resampling.LANCZOS)
        output = io.BytesIO()
        image.save(output, format="PNG", optimize=True)
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def perceptual_fingerprint(path: Path) -> str:
    with Image.open(path) as image:
        pixels = list(ImageOps.fit(image.convert("L"), (16, 16), method=Image.Resampling.BILINEAR).getdata())
    mean = sum(pixels) / max(1, len(pixels))
    bits = "".join("1" if value >= mean else "0" for value in pixels)
    return f"{int(bits, 2):064x}"


def fingerprint_distance(left: str, right: str) -> int:
    if not left or not right:
        return 256
    try:
        return (int(left, 16) ^ int(right, 16)).bit_count()
    except ValueError:
        return 256


def safe_name(value: str, default: str = "episode") -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in {"-", "_", "."} else "_" for ch in value)
    return cleaned or default


def post_json(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None, timeout: float = 30.0) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8", **(headers or {})},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_json_object(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        return json.loads(cleaned[start:end + 1])
    raise ValueError("model_response_not_json")


class VisionIdentityService:
    """Generic event-driven identity processor for image-capable endpoints.

    It watches normalized Device Fabric events and a configured latest-frame
    file. The service deliberately has no board-specific dependency: any camera
    endpoint can feed it by emitting an event and writing a frame preview.
    """

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.fabric_url = str(config.get("fabric_url", "http://127.0.0.1:8791")).rstrip("/")
        self.data_dir = self._path(config.get("data_dir", "data/device_fabric"))
        self.events_path = self._path(config.get("events_path", self.data_dir / "events.jsonl"))
        self.frame_path = self._path(config.get("frame_path", "data/camera_serial/latest_frame.png"))
        self.allowed_dir = self._path(config.get("allowed_people_dir", "data/device_fabric/identity/allowed_people"))
        self.people_dir = self._path(config.get("people_dir", "data/device_fabric/identity/people"))
        self.episodes_dir = self._path(config.get("episodes_dir", "data/device_fabric/identity/episodes"))
        self.system_prompt_path = self._path(config.get("system_prompt", "config/prompts/uagentos_device_microkernel_system.md"))
        self.poll_seconds = float(config.get("poll_seconds", 1.0))
        self.throttle_seconds = float(config.get("throttle_seconds", 60.0))
        self.merge_window_seconds = float(config.get("merge_window_seconds", 20.0))
        self.reassess_min_seconds = float(config.get("reassess_min_seconds", 6.0))
        self.known_min_confidence = float(config.get("known_min_confidence", 0.72))
        self.scene_change_distance = int(config.get("scene_change_distance", 42))
        self.instance_lock_path = self._path(config.get(
            "instance_lock_path", self.data_dir / "vision_identity_service.lock"))
        self.emit_alert_events = bool(config.get("emit_alert_events", False))
        self.source_id = str(config.get("source_id", "service:vision_identity"))
        self.start_at_end = bool(config.get("start_at_end", True))
        self.last_offset = 0
        self._instance_lock = None
        self._recent_frames: dict[str, float] = {}

    def _path(self, value: Any) -> Path:
        path = Path(str(value)).expanduser()
        return path if path.is_absolute() else PROJECT_ROOT / path

    def run(self) -> None:
        self.allowed_dir.mkdir(parents=True, exist_ok=True)
        self.people_dir.mkdir(parents=True, exist_ok=True)
        self.episodes_dir.mkdir(parents=True, exist_ok=True)
        self.instance_lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._instance_lock = self.instance_lock_path.open("a+")
        try:
            fcntl.flock(self._instance_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"Vision identity service already running: {self.instance_lock_path}", flush=True)
            return
        print(f"Vision identity service watching {self.events_path}", flush=True)
        print(f"Frame source: {self.frame_path}", flush=True)
        print(f"Identity database: {self.people_dir}", flush=True)
        if self.start_at_end and self.events_path.exists():
            self.last_offset = self.events_path.stat().st_size
        while True:
            for event in self._read_new_events():
                self._maybe_process_event(event)
            time.sleep(self.poll_seconds)

    def _read_new_events(self) -> list[dict[str, Any]]:
        if not self.events_path.exists():
            return []
        with self.events_path.open("rb") as fh:
            fh.seek(self.last_offset)
            raw = fh.read()
            self.last_offset = fh.tell()
        events: list[dict[str, Any]] = []
        for line in raw.decode("utf-8", "replace").splitlines():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return events

    def _maybe_process_event(self, event: dict[str, Any]) -> None:
        wanted = set(self.config.get("match_event_types", ["environment.vision.detection"]))
        if event.get("type") not in wanted:
            return
        frame_path = self._event_frame_path(event)
        if not frame_path.exists():
            print(f"[identity] frame not ready: {frame_path}", flush=True)
            return

        frame_key = str(frame_path.resolve())
        now = time.time()
        self._recent_frames = {
            key: seen_at for key, seen_at in self._recent_frames.items()
            if now - seen_at < max(self.throttle_seconds, 60.0)
        }
        if frame_key in self._recent_frames:
            print(f"[identity] duplicate evidence ignored: {frame_path.name}", flush=True)
            return
        self._recent_frames[frame_key] = now

        try:
            current_fingerprint = perceptual_fingerprint(frame_path)
        except Exception:
            current_fingerprint = ""

        episode = self._load_episode(event)
        if self._same_open_episode(episode, event, now):
            if self._should_reassess_episode(
                episode, event, frame_path, current_fingerprint, now
            ):
                previous = episode.get("identity") or {}
                result = self.assess(event, frame_path)
                result = self._align_with_edge_event(event, result)
                result = self._apply_identity_policy(result)
                should_emit = self._result_warrants_emit(previous, result)
                self._remember_episode(
                    event, result, emit=should_emit, frame_path=frame_path,
                    frame_fingerprint=current_fingerprint,
                )
                if should_emit:
                    self.emit_assessment(event, result)
                    print(f"[identity] reassessed episode {episode.get('id')} with better evidence", flush=True)
                else:
                    print(f"[identity] reassessed episode {episode.get('id')} without a better conclusion", flush=True)
                return
            episode["last_seen_at"] = now
            episode["seen_count"] = int(episode.get("seen_count", 0)) + 1
            episode["last_raw_event"] = self._event_signature(event)
            self._save_episode(event, episode)
            print(f"[identity] merged observation into episode {episode.get('id')}", flush=True)
            return

        result = self.assess(event, frame_path)
        result = self._align_with_edge_event(event, result)
        result = self._apply_identity_policy(result)
        if result.get("status") in {"skipped", "error"}:
            self._remember_episode(
                event, result, emit=False, frame_path=frame_path,
                frame_fingerprint=current_fingerprint, reset_episode=True,
            )
            print(f"[identity] not emitted: {result.get('reason')}", flush=True)
            return
        self._remember_episode(
            event, result, emit=True, frame_path=frame_path,
            frame_fingerprint=current_fingerprint, reset_episode=True,
        )
        self.emit_assessment(event, result)

    def _episode_key(self, event: dict[str, Any]) -> str:
        source = str(event.get("source") or "unknown_source")
        return safe_name(source)

    def _episode_path(self, event: dict[str, Any]) -> Path:
        return self.episodes_dir / f"{self._episode_key(event)}.json"

    def _event_signature(self, event: dict[str, Any]) -> str:
        payload = event.get("payload") or {}
        compact = {
            "source": event.get("source"),
            "type": event.get("type"),
            "severity": payload.get("severity"),
            "detections": payload.get("detections"),
            "device": payload.get("device"),
        }
        return hashlib.sha1(json.dumps(compact, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

    def _load_episode(self, event: dict[str, Any]) -> dict[str, Any]:
        path = self._episode_path(event)
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_episode(self, event: dict[str, Any], episode: dict[str, Any]) -> None:
        path = self._episode_path(event)
        path.write_text(json.dumps(episode, ensure_ascii=False, indent=2), encoding="utf-8")

    def _same_open_episode(self, episode: dict[str, Any], event: dict[str, Any], now: float) -> bool:
        if not episode:
            return False
        last_seen = float(episode.get("last_seen_at", 0) or 0)
        last_assessed = float(episode.get("last_assessed_at", 0) or 0)
        if now - last_seen > self.merge_window_seconds:
            return False
        if now - last_assessed > self.throttle_seconds:
            return False
        return True

    def _should_reassess_episode(self, episode: dict[str, Any], event: dict[str, Any],
                                 frame_path: Path, current_fingerprint: str,
                                 now: float) -> bool:
        if not self._edge_reports_target(event):
            return False
        last_assessed = float(episode.get("last_assessed_at", 0) or 0)
        if now - last_assessed < self.reassess_min_seconds:
            return False
        if str(frame_path) == str(episode.get("last_frame_path") or ""):
            return False
        previous = episode.get("identity") or {}
        if str(previous.get("status") or "") in {"uncertain", "error"}:
            return frame_path.exists()
        distance = fingerprint_distance(
            str(episode.get("frame_fingerprint") or ""), current_fingerprint
        )
        return frame_path.exists() and distance >= self.scene_change_distance

    @staticmethod
    def _result_warrants_emit(previous: dict[str, Any], current: dict[str, Any]) -> bool:
        rank = {"error": 0, "skipped": 0, "uncertain": 1, "stranger": 2, "known": 3}
        previous_status = str(previous.get("status") or "uncertain")
        current_status = str(current.get("status") or "uncertain")
        if current_status != previous_status and current_status not in {"error", "skipped"}:
            return True
        if current_status == "known" and current.get("known_person") != previous.get("known_person"):
            return True
        if rank.get(current_status, 1) > rank.get(previous_status, 1):
            return True
        try:
            return float(current.get("confidence") or 0) >= float(previous.get("confidence") or 0) + 0.25
        except (TypeError, ValueError):
            return False

    def _remember_episode(self, event: dict[str, Any], result: dict[str, Any], emit: bool,
                          frame_path: Path | None = None,
                          frame_fingerprint: str = "",
                          reset_episode: bool = False) -> None:
        now = time.time()
        episode = {} if reset_episode else self._load_episode(event)
        episode.update({
            "id": episode.get("id") or f"episode_{int(now)}_{self._episode_key(event)}",
            "source": event.get("source"),
            "event_type": event.get("type"),
            "first_seen_at": episode.get("first_seen_at") or now,
            "last_seen_at": now,
            "last_assessed_at": now,
            "seen_count": int(episode.get("seen_count", 0)) + 1,
            "last_raw_event": self._event_signature(event),
            "identity": result,
            "last_emitted": bool(emit),
            "updated_at": now_iso(),
        })
        if frame_path is not None:
            episode["last_frame_path"] = str(frame_path)
        if frame_fingerprint:
            episode["frame_fingerprint"] = frame_fingerprint
        self._save_episode(event, episode)

    def _load_people(self) -> list[dict[str, Any]]:
        people: list[dict[str, Any]] = []
        for path in sorted(self.people_dir.glob("*.yaml")):
            try:
                raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            except Exception:
                continue
            raw.setdefault("id", path.stem)
            raw["_path"] = str(path)
            people.append(raw)
        return people

    def _system_prompt(self) -> str:
        if self.system_prompt_path.exists():
            return self.system_prompt_path.read_text(encoding="utf-8").strip()
        return "你是 UAgentOS 的管家智能层，负责把 endpoint observation 合成为 episode，再用人话通知用户。"

    def _event_frame_path(self, event: dict[str, Any]) -> Path:
        payload = event.get("payload") or {}
        raw = payload.get("frame_path")
        if raw:
            path = self._path(raw)
            if path.exists():
                return path
        for _ in range(5):
            path = self._nearest_event_frame(payload)
            if path is not None:
                return path
            time.sleep(0.4)
        if self._edge_reports_target(event):
            return self.frame_path.parent / "_missing_event_bound_frame.png"
        return self.frame_path

    def _nearest_event_frame(self, payload: dict[str, Any]) -> Path | None:
        try:
            event_frame = int(payload.get("frame", 0) or 0)
        except (TypeError, ValueError):
            event_frame = 0
        if event_frame <= 0:
            return None

        frames_dir = self.frame_path.parent / "frames"
        if not frames_dir.exists():
            return None

        best_path: Path | None = None
        best_distance = 999999
        for path in frames_dir.glob("frame_*.png"):
            try:
                frame = int(path.stem.split("_")[-1])
            except (TypeError, ValueError):
                continue
            distance = abs(frame - event_frame)
            if distance <= 20 and distance < best_distance:
                best_path = path
                best_distance = distance
                if distance == 0:
                    break
        return best_path

    @staticmethod
    def _edge_reports_target(event: dict[str, Any]) -> bool:
        payload = event.get("payload") or {}
        try:
            detections = payload.get("detections") or []
            for detection in detections:
                count = int((detection or {}).get("count", 0) or 0)
                if count > 0:
                    return True
        except (TypeError, ValueError):
            pass
        summary = str(payload.get("summary") or "")
        state = ""
        if payload.get("detections"):
            state = str((payload["detections"][0] or {}).get("state") or "")
        return "NO_TARGET" not in summary and "NO_TARGET" not in state

    def _align_with_edge_event(self, event: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        if not self._edge_reports_target(event):
            return result
        if str(result.get("status") or "") == "known":
            return result

        message = str(result.get("message") or result.get("reason") or "")
        no_person_markers = ("没人", "没有人", "没看到人", "无人", "地面", "门缝")
        if any(marker in message for marker in no_person_markers):
            adjusted = dict(result)
            adjusted["status"] = "uncertain"
            adjusted["known_person"] = None
            adjusted["display_name"] = None
            adjusted["confidence"] = min(float(adjusted.get("confidence") or 0.4), 0.5)
            adjusted["reason"] = (
                "edge endpoint reported a target, but the transferred low-resolution frame was not enough "
                "for reliable identity confirmation"
            )
            adjusted["message"] = "摄像头已经触发了目标检测，我看到疑似有人在场，但这帧画质不足以稳定确认身份。"
            return adjusted
        return result

    def _apply_identity_policy(self, result: dict[str, Any]) -> dict[str, Any]:
        status = str(result.get("status") or "")
        try:
            confidence = float(result.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        different_evidence = str(result.get("different_identity_evidence") or "").strip()

        # The model supplies perception; this layer enforces the identity
        # contract.  Explicit mismatch evidence cannot be narrated as "maybe
        # the owner", regardless of endpoint brand or camera type.
        if status == "uncertain" and different_evidence and confidence >= 0.5:
            adjusted = dict(result)
            adjusted["status"] = "stranger"
            adjusted["known_person"] = None
            adjusted["display_name"] = None
            adjusted["reason"] = different_evidence
            return adjusted

        if status != "known":
            return result
        if confidence >= self.known_min_confidence and not different_evidence:
            return result

        adjusted = dict(result)
        adjusted["status"] = "uncertain"
        adjusted["known_person"] = None
        adjusted["display_name"] = None
        adjusted["confidence"] = confidence
        adjusted["reason"] = different_evidence or (
            f"identity confidence {confidence:.2f} is below known_min_confidence "
            f"{self.known_min_confidence:.2f}; keep as uncertain instead of owner"
        )
        adjusted["message"] = "摄像头前出现了一个人，但这帧不足以确认是你，我先按不确定处理。"
        return adjusted

    def assess(self, event: dict[str, Any], frame_path: Path | None = None) -> dict[str, Any]:
        frame_path = frame_path or self._event_frame_path(event)
        provider = self.config.get("provider", {})
        api_key = self._provider_api_key(provider)
        if not api_key:
            return {
                "status": "skipped",
                "known_person": None,
                "reason": "missing_api_key_env",
                "model": provider.get("model"),
            }
        people = self._load_people()
        content: list[dict[str, Any]] = [{
            "type": "text",
            "text": (
                "当前摄像头触发帧如下。请结合 UAgentOS identity database 判断这次 episode 的语义。"
                "注意：这个事件已经由端侧视觉模型触发，端侧认为画面里有目标；你的任务主要是身份判断，不要轻易说现场没有人。"
                "这是低清端侧摄像头帧，但身份识别必须保守：不要因为端侧检测到了人，就默认是 owner。"
                "下方第一张图片始终是当前观测；后续图片才是按人物标注的身份库参考图，禁止颠倒二者。"
                "请把当前帧和 identity database 的 reference image 做身份比对，重点比较性别呈现、脸型、发型、眼镜、五官位置和整体轮廓。"
                "只有当前帧与参考图高度一致时才返回 known，confidence 必须不低于 0.72。"
                "如果只是有点像、画质不足、姿态/光照/遮挡导致无法确认，返回 uncertain。"
                "如果明显不是同一个人，例如性别呈现、发型、脸型或五官布局明显不一致，必须返回 stranger，不能因为当前帧低清而降级成 uncertain。"
                "只返回 JSON："
                "{\"status\":\"known|stranger|uncertain\",\"known_person\":\"person id 或 null\","
                "\"display_name\":\"称呼或 null\",\"confidence\":0到1,\"same_identity_evidence\":\"相同证据或空\","
                "\"different_identity_evidence\":\"差异证据或空\",\"reason\":\"简短中文原因\","
                "\"message\":\"给用户的一句自然语言提醒\"}。"
                "message 要像管家对用户说话，不要复读模型标签或机器日志。"
            ),
        }]
        content.append({"type": "image_url", "image_url": {"url": image_data_url(frame_path)}})
        for person in people:
            public_profile = {k: v for k, v in person.items() if not k.startswith("_")}
            content.append({"type": "text", "text": f"identity profile: {json.dumps(public_profile, ensure_ascii=False)}"})
            for ref_value in person.get("reference_images") or []:
                ref = self._path(ref_value)
                if ref.exists() and ref.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                    content.append({"type": "text", "text": f"reference image for person_id={person.get('id')}"})
                    content.append({"type": "image_url", "image_url": {"url": image_data_url(ref)}})
                    content.append({"type": "text", "text": f"edge-normalized reference for person_id={person.get('id')}"})
                    content.append({"type": "image_url", "image_url": {"url": normalized_reference_data_url(ref)}})

        base_url = str(provider.get("base_url", "https://dashscope.aliyuncs.com/compatible-mode/v1")).rstrip("/")
        payload = {
            "model": provider.get("model", "qwen-vl-plus"),
            "messages": [
                {"role": "system", "content": self._system_prompt() + "\n只输出一个 JSON 对象，不要 Markdown。"},
                {"role": "user", "content": content},
            ],
            "temperature": float(provider.get("temperature", 0.1)),
        }
        try:
            response = post_json(
                f"{base_url}/chat/completions",
                payload,
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=float(provider.get("timeout", 45.0)),
            )
            text = response["choices"][0]["message"]["content"]
            try:
                return parse_json_object(text)
            except Exception:
                return {
                    "status": "uncertain",
                    "known_person": None,
                    "display_name": None,
                    "confidence": 0.0,
                    "reason": "model_response_not_json",
                    "message": "摄像头前有人出现，但这次身份判断没有形成可靠结论，我先按不确定处理。",
                    "model": provider.get("model", "qwen-vl-plus"),
                }
        except Exception as exc:
            return {
                "status": "error",
                "known_person": None,
                "reason": str(exc),
                "model": provider.get("model", "qwen-vl-plus"),
            }

    def _provider_api_key(self, provider: dict[str, Any]) -> str:
        env_name = str(provider.get("api_key_env", "DASHSCOPE_API_KEY"))
        if os.getenv(env_name):
            return str(os.getenv(env_name))
        if provider.get("api_key"):
            return str(provider.get("api_key"))

        profile_path = self._path(provider.get("profile_config", "config/profiles.yaml"))
        profile_path_parts = str(provider.get("profile_key_path", "roles.assistant.llm.api_key")).split(".")
        if not profile_path.exists():
            return ""
        try:
            cur: Any = yaml.safe_load(profile_path.read_text(encoding="utf-8")) or {}
            for part in profile_path_parts:
                cur = cur[part]
            return str(cur or "")
        except Exception:
            return ""

    def emit_assessment(self, source_event: dict[str, Any], result: dict[str, Any]) -> None:
        status = str(result.get("status") or "uncertain")
        severity = "warning" if status in {"stranger", "error"} else "notice"
        summary = self._compose_summary(result)
        frame_path = self._event_frame_path(source_event)
        payload = {
            "severity": severity,
            "summary": summary,
            "identity": result,
            "source_event": source_event.get("type"),
            "source_endpoint": source_event.get("source"),
            "frame_path": str(frame_path),
            "recipient": self.config.get("recipient", "owner"),
            "observed_at": now_iso(),
        }
        try:
            post_json(f"{self.fabric_url}/api/events", {
                "type": "environment.identity.assessment",
                "source": self.source_id,
                "payload": payload,
            }, timeout=8.0)
            if severity == "warning" and self.emit_alert_events:
                post_json(f"{self.fabric_url}/api/events", {
                    "type": "environment.alert",
                    "source": self.source_id,
                    "payload": payload,
                }, timeout=8.0)
            print(f"[identity] {status}: {summary}", flush=True)
        except Exception as exc:
            print(f"[identity] emit failed but service continues: {exc}", flush=True)

    def _compose_summary(self, result: dict[str, Any]) -> str:
        message = str(result.get("message") or "").strip()
        status = str(result.get("status") or "uncertain")
        identity_claim_conflicts = (
            status in {"uncertain", "stranger"}
            and any(marker in message for marker in ("像你", "是你", "就是你"))
        )
        if message and not identity_claim_conflicts:
            return message
        display_name = result.get("display_name") or result.get("known_person")
        if status == "known" and display_name:
            return f"我看到 {display_name} 出现在摄像头前，当前没有异常。"
        if status == "stranger":
            return "摄像头前出现了一个不在熟悉人员库里的人，我先提醒你一下。"
        if status == "uncertain":
            return "摄像头前有人出现，但当前画面不足以确认身份。"
        return str(result.get("reason") or f"identity status: {status}")


def load_config(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def main() -> int:
    parser = argparse.ArgumentParser(description="UAgentOS generic vision identity service")
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    VisionIdentityService(load_config(Path(args.config))).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
