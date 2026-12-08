# Official OpenVela AI Agent Integration

This project uses the official OpenVela `packages_ai_agent` package as the
device-side Agent core on Gemini-S1. UAgentOS contributes the device-fabric
architecture, capability vocabulary, and cross-device story, but the contest
runtime is OpenVela-native: the user talks to the OpenVela Agent, the Agent
selects tools, and the board executes actions through NuttX/OpenVela services.

## Ground Truth From The Official Package

The official package provides:

- `ai_agent` as a NuttX/OpenVela application.
- A ReAct loop in `src/core/agent_loop.c`.
- Tool registration in `src/tools/tool_registry.c`.
- Skill loading from `/data/agent/skills/*.md`.
- CLI channel through `ask <text>` in NSH.
- LLM routing through `set_llm`, including `qwen`, `deepseek`, `kimi`, `openai`,
  and OpenAI-compatible endpoints.
- Device and shell tools such as `run_shell`, `get_current_time`,
  `camera_capture`, `analyze_image`, music tools, voice tools, MQTT, WebSocket,
  MCP, and OpenClaw Node support.

So the engineering target is not a separate Python Agent running beside
OpenVela. The target is:

1. Build or enable `packages_ai_agent` in the Gemini-S1 OpenVela firmware.
2. Install Gemini-S1 smart-home skills under `/data/agent/skills/`.
3. Expose board sensors and device endpoints as OpenVela tools or safe NSH
   commands.
4. Use OpenClaw Node, MCP, MQTT, or WebSocket to bridge UAgentOS-managed devices
   such as QQ, camera events, and the Xiaomi speaker.

## Runtime Shape

```text
User natural language
        |
        v
OpenVela AI Agent on Gemini-S1
        |
        +-- local tools: sensors, screen, audio, WiFi, shell, time
        |
        +-- skills: smart-home policy, environment monitor, device fabric
        |
        +-- remote tools: UAgentOS gateway / OpenClaw Node / MCP / MQTT
```

The Gemini-S1 board remains the smart-home Agent node. A cloud LLM may still be
used as the language backend, but planning and tool dispatch are initiated by
the OpenVela Agent process.

## Why This Matches The Contest

The contest asks for:

- Custom smart-home tools.
- Natural-language closed loop: intent -> tool call -> result.
- Reproducible build/run docs.
- Optional advanced tasks: Skill files, multi-device collaboration, MCP,
  multiple LLM backends, security, UI, and real board adaptation.

The official package already has the exact extension points. This project adds
Gemini-S1-specific smart-home capabilities while keeping the contest-facing
runtime inside OpenVela.

Natural-language understanding should come from the OpenVela Agent loop and its
LLM backend. Keyword-style routing in `native_openvela/` exists only so the
tool contracts can be exercised on a development host; it should not be used as
the final explanation for why a phrase such as "现在室温多少度" works.

## Deployment Ladder

1. **Runtime capability probe**
   Use PhoenixSuit ADB/NSH to check whether the flashed image already contains
   `ai_agent`, `ask`, `set_llm`, `run_shell`, interpreters, writable `/data`,
   sensor device nodes, WiFi, and voice tools.

2. **No rebuild path**
   If `ai_agent` is already present, push skills and config:

   ```bash
   adb shell "mkdir -p /data/agent/skills"
   adb push skills/gemini_s1_smart_home.md /data/agent/skills/
   adb shell "set_llm qwen <api_key>"
   adb shell "ask 查询当前温湿度和设备状态"
   ```

3. **Firmware rebuild path**
   If `ai_agent` is not present, copy or link `packages_ai_agent` into the
   OpenVela source tree, enable `Application Configuration -> Packages ->
   Vela AI Agent`, enable required channel/tool Kconfig options, build the
   Gemini-S1 config, pack an image, and flash it through PhoenixSuit.

4. **External-device path**
   Keep camera events, QQ, Xiaomi speaker, and future printer integration behind
   capability interfaces. The OpenVela Agent should call capabilities such as
   `notify.send`, `speaker.say`, `vision.snapshot`, or `printer.print_photo`
   through Node/MCP/MQTT, not by hardcoding a device product name inside the
   reasoning loop.

## Gemini-S1 Board Capabilities To Use First

The user-provided board notes indicate:

- SHTC3 temperature/humidity sensor:
  `/dev/sensor/temp0`, `/dev/sensor/humi0`.
- LTR553 light/proximity sensor:
  `/dev/sensor/light0`, `/dev/sensor/prox0`.
- Display/UI stack with LVGL/UiKit.
- Built-in WiFi and Bluetooth.
- Built-in microphone and audio path on the board family.

These make a good first complete scene:

> “Gemini-S1 is a smart-home edge Agent. It understands natural language, reads
> local environment sensors, reports device status, and uses cross-device tools
> to notify QQ or make a speaker speak.”

## Current Project Position

The repository keeps two tracks:

- `native_openvela/`: standalone C fallback used to verify tool semantics on the
  host and to keep the code small enough to inspect.
- `official_extension/` and `skills/`: the OpenVela-native path that should be
  used for the competition submission and real Gemini-S1 firmware work.

## Built Gemini-S1 Image

The official Agent path has been applied to the full OpenVela source tree:

```text
/path/to/openvela
```

The active Gemini-S1 config is:

```text
vendor/allwinnertech/boards/r528/r528s3-gemini-s1/configs/nsh_minidisplay
```

The generated PhoenixSuit image is:

```text
E:\GEMINI-S1\openvela_agent_build\gemini_s1_openvela_agent_uagentos.img
```

The source-tree output is:

```text
vendor/allwinnertech/lichee/out/r528s3/gemini-s1_nand/rtos_nuttx_r528s3-gemini-s1_uart0_128Mnand.img
```

Checksum:

```text
62ec0c0aa2c0b453b3193ad91dd1c7b903662eaf66c119a07a063fa3b6bb7004
```

The built firmware includes:

- `ai_agent` as the board-side OpenVela Agent entrypoint.
- `Gemini-S1 Home Agent` as node identity.
- `gemini_environment_read` for SHTC3 and LTR553 sensor readings through uORB.
- `gemini_device_status` for board status.
- `gemini_home_state_set` for board-side smart-home state persistence.
- `gemini_capability_emit` for generic UAgentOS/OpenClaw-style endpoint actions.
- `gemini_qq_notify` for direct board-to-QQ owner notification.
- `gemini_audio_speak` for board-side audio speech events, with separate
  `queued` and `delivered` state so the Agent does not claim an unconfirmed
  Bluetooth speaker action.

Run after flashing:

```text
ai_agent
set_llm https://dashscope.aliyuncs.com/compatible-mode/v1 openai/qwen-plus <API_KEY>
ask 现在室温、湿度、光照和设备状态怎么样？
ask 让音箱播报当前温湿度，并给我记录这次状态变化。
```
