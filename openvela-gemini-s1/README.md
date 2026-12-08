# Gemini-S1 OpenVela Agent Extension

该目录将 UAgentOS 的现实设备能力范式接入 Gemini-S1 上的 OpenVela Agent。Agent 核心运行在板端，通过原生 C 工具读取环境、检查设备状态、记录场景状态、发送 QQ 图文、请求音频播报，并接收外部视觉节点事件。

## 原生工具

- `gemini_environment_read`：读取 SHTC3 温湿度和 LTR553 光照/接近观测。
- `gemini_device_status`：查询板端时间、运行时间、内存和节点状态。
- `gemini_home_state_set`：记录设备或场景状态变化。
- `gemini_capability_emit`：发布跨节点能力事件。
- `gemini_qq_notify`：由 Gemini-S1/OpenVela Agent 直接向 QQ 发送自然语言与图片通知。
- `gemini_audio_speak`：请求现场语音播报，并区分已送达、已排队和失败。

此外，`device.time.sync` 与 `scripts/gemini_s1_timekeeper.py` 用于校准板端时间并回读验证，使传感器观测、事件和日志共享可信时间线。

## 接入官方 OpenVela Agent

准备 OpenVela 源码和 `packages_ai_agent` 后执行：

```bash
./scripts/install_official_agent_extension.sh /path/to/openvela
```

构建 Gemini-S1 镜像：

```bash
export OPENVELA_ROOT=/path/to/openvela
export WIFI_SSID='your-network'
export WIFI_PASSWORD='your-password'
./scripts/build_openvela_agent_image.sh
```

构建脚本会合并 Agent 配置、注册 Gemini-S1 工具、安装 Skill，并把 Tool Registry 写入镜像数据分区。

## QQ 板端配置

在设备本地创建 `/data/ai_agent/config/qqbot.json`：

```json
{
  "app_id": "<qq-app-id>",
  "client_secret": "<qq-client-secret>",
  "user_openid": "<recipient-openid>"
}
```

该文件只存在于设备，不应提交到仓库。`gemini_qq_notify` 会分别返回配置、鉴权、网络请求和提供方结果，避免把请求成功误判为消息送达。

## 时间校准

```bash
python scripts/gemini_s1_timekeeper.py --help
```

校时脚本比较主机与 Gemini-S1 时间，仅在时间缺失或漂移超过阈值时写入，并在操作后回读验证。

## Skill

`skills/gemini_s1_smart_home.md` 描述环境问答、温度播报和综合视觉监控的工具选择、参数约束与失败策略。修改 Skill 可以扩展多步骤场景，无需改写 Agent 推理核心。

## 上游许可

OpenVela `packages_ai_agent` 的 Apache-2.0 LICENSE 与 NOTICE 保存在 `licenses/`。
