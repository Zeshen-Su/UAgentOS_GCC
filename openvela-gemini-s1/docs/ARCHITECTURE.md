# Architecture

## Model

OpenVela is treated as the embedded operating system and Agent service kernel that can carry the UAgentOS device-microkernel design. The clean abstraction is not two separate agents glued together; it is one capability-oriented Agent system whose embedded form runs on Gemini-S1 and whose household action surface can extend through UAgentOS Device Fabric.

The Agent does not reason in terms of product-specific branches. It reasons over endpoint capabilities.

```text
user language
  -> intent
  -> capability
  -> endpoint selection
  -> transport adapter
  -> observation
  -> final response / follow-up action
```

The board-facing path must use the official OpenVela Agent planner and tool
registry. Any deterministic intent code under `native_openvela/` is only a
host-verifiable safety harness for exercising tool contracts when the cloud LLM
or board is unavailable; it is not the architectural source of natural-language
understanding.

## Runtime Layers

| Layer | Implementation |
| --- | --- |
| Natural-language runtime | official `packages_ai_agent` ReAct loop on OpenVela |
| Tool registry | official `tool_registry.c` plus provider extensions |
| Endpoint registry | `config/uagentos_endpoint_registry.json` |
| Gemini-S1 local tools | `official_extension/gemini_s1_tools.c` |
| Board-side Skill policy | `skills/gemini_s1_smart_home.md` |
| Gemini-S1 bring-up transport | `board_bridge/gemini_adb.py` when ADB is available |
| Device-fabric service plane | OpenClaw Node / MCP / MQTT / WebSocket, with UAgentOS-compatible endpoints |
| Host-verifiable fallback layer | `native_openvela/` |
| Operation traces | `logs/*.jsonl` |

## Gemini-S1 Role

Gemini-S1 runs OpenVela/NuttX and should host the official `ai_agent` application from `packages_ai_agent`. ADB/NSH is only a bring-up and diagnostics channel. The final runtime should let OpenVela's own `ask` channel, Skill loader, and tool registry drive the smart-home loop.

In this architecture, Gemini-S1 is not a separate product bolted onto UAgentOS. It is the embedded OpenVela form of the same system:

- local device tools such as LED, display health, time, and telemetry;
- endpoint health observation through `date`, `uptime`, `free`, `ifconfig`, and `ps`;
- provider-style native C tool handlers registered through `tool_registry_register_provider()`.

The registered Gemini-S1 provider currently exposes:

- `gemini_environment_read`: SHTC3 temperature/humidity and LTR553 light/proximity through uORB.
- `gemini_device_status`: board time, uptime, memory and node status.
- `gemini_home_state_set`: board-side home-state evidence.
- `gemini_capability_emit`: generic endpoint capability event outbox.
- `gemini_qq_notify`: board-native QQ owner notification endpoint.
- `gemini_audio_speak`: board-native audio speech request endpoint; it reports
  event queueing separately from confirmed speaker playback.

The wider UAgentOS design supplies the cross-device service plane:

- multimodal model calls;
- cross-endpoint policy and memory;
- QQ, speaker, camera, printer, and future household devices.

This keeps local sensing and tool dispatch on the embedded board while allowing the heavy LLM backend and heterogeneous household devices to sit behind OpenVela-supported channels. The single endpoint-capability contract remains stable whether a capability is local, a Node, an MCP tool, an MQTT endpoint, or a UAgentOS gateway.

## Speaker Chain

Natural-language audio control uses the same capability surface:

```text
"让音箱播报 ..."
  -> OpenVela Agent intent: communication.audio.speak
  -> Fabric event: communication.audio.speak.request
  -> device-fabric route: role=speaker + capability=communication.audio.speak
  -> Bluetooth audio endpoint: 小米智能音箱-8204
```

The route does not depend on a product-specific command branch. The Windows adapter classifies Bluetooth audio sinks into `room_speaker`, `headphones`, or generic audio output, so the speaker route prefers room speakers over personal earphones.

On Gemini-S1, the clean final route is Bluetooth A2DP Source from board to
speaker. Until that firmware capability and pairing state are confirmed,
`gemini_audio_speak` must return `queued=true, delivered=false` instead of
pretending the speaker has spoken.

## Endpoint Families

- Embedded Agent service kernel: Gemini-S1/OpenVela.
- Vision endpoint: Camera provider.
- Human communication endpoint: QQ.
- Audio endpoint: Xiaomi speaker.
- Physical output endpoint: Xiaomi photo printer.

These endpoints are represented uniformly in `config/uagentos_endpoint_registry.json`.

## Competition Requirements

| Requirement | System Component |
| --- | --- |
| Custom smart-home tools | `light.set`, `environment.read`, `device.status`, `device.time.sync` |
| Natural-language closed loop | runtime traces contain intent, action, observation, final |
| OpenVela platform | Gemini-S1 OpenVela/NuttX board with ADB/NSH transport |
| Reproducible instructions | `README.md`, `docs/RUNBOOK.md`, `docs/FLASHING.md` |
| Error handling | all board commands return `ok`, `returncode`, `stdout`, `stderr` |

## Native OpenVela Target

The OpenVela-native target should preserve the same capability schemas:

- `light.set(room, on)`
- `environment.read(room)`
- `device.status()`
- `device.discover()`
- `device.time.sync()`
- `communication.audio.speak(text)`
- `output.print.image(image_ref)`

The implementation detail changes from ADB transport to native OpenVela Agent tool registration; the capability contract remains stable.

The official target now has:

```text
packages_ai_agent/agent_main
  -> tool_registry_init
  -> gemini_register_smart_home_tools
  -> skill_loader_init
  -> agent_loop_init
  -> ask / MQTT / Node / MCP / Voice channels
```

The board can call a cloud LLM backend while keeping local sensors, diagnostics, Skill matching, and tool dispatch under OpenVela control. That is the practical edge-intelligence boundary for Gemini-S1: embedded Agent kernel and tools on the board, heavy model inference outside when needed.
