# UAgentOS Device Fabric Runtime

该目录包含视觉节点接入、事件证据绑定、能力路由、QQ 图文通知和音频反馈所需的 UAgentOS 运行时子集。

## 主要模块

- `apps/fabric_bridge/endpoint_ingress.py`：接收符合配置协议的外部视觉事件与图像分片。
- `apps/fabric_bridge/vision_identity_service.py`：将图片与事件组织为可解释视觉事件。
- `modules/device_fabric/`：节点发现、能力注册、策略、事件路由、执行和链路状态。
- `gateways/qqbot/`：QQ 文本与图片消息接口。
- `personas/butler/SOUL.md`：面向用户的自然语言行为约束；环境数据必须来自真实观测。

## 安装

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 配置

复制 `config/capabilities.example.yaml` 为 `config/capabilities.yaml`，并通过环境变量提供凭据：

```bash
export UAGENTOS_QQBOT_APP_ID='<qq-app-id>'
export UAGENTOS_QQBOT_CLIENT_SECRET='<qq-client-secret>'
export UAGENTOS_QQ_NOTIFY_USER_OPENID='<recipient-openid>'
export DASHSCOPE_API_KEY='<multimodal-model-api-key>'
```

不使用视觉语义模型时，可以关闭身份服务中的模型提供方；结构化事件入口仍可接收外部程序生成的检测事件；本目录不提供目标检测器。

## 启动

```bash
python apps/fabric_bridge/server.py --host 127.0.0.1 --port 8791
python apps/fabric_bridge/endpoint_ingress.py \
  --config config/device_fabric/camera_tcp_endpoint.example.yaml
python apps/fabric_bridge/vision_identity_service.py \
  --config config/device_fabric/vision_identity_service.yaml
```

WSL/Windows 混合网络可使用 `tools/tcp_relay.py` 暴露局域网端口。Windows Python 和 relay 路径通过 `UAGENTOS_WINDOWS_PYTHON`、`UAGENTOS_WINDOWS_RELAY` 设置。

## 数据与隐私

运行时会在 `data/` 目录生成事件、图片、日志和执行记录。该目录默认不进入版本控制。身份参考图、QQ 收件人标识和所有密钥必须保存在本地。

## 相机示例配置边界

两个 camera 配置是 TCP JSON 行协议和串口协议示例，保留图像分片与事件字段约定。它们不自动适配任意相机；设备侧或外部视觉程序必须提供匹配消息。切换设备后应重新核验格式、图像结果与权限。
