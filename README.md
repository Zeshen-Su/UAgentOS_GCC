# UAgentOS_GCC — Device Link Experiments

设备调用、连接监测与断连实验工具。面向已经接入的设备，观察连接变化后接口是否仍可调用、结果是否返回，为恢复条件分析提供依据。

## 代码范围

- `uagentos-runtime/`：主机侧设备适配接口、事件接收、TCP 转发、连接监测及结果反馈。
- `openvela-gemini-s1/`：可选的历史平台集成示例，保留上游许可，不作为本项目必选设备或验收要求。
- `docs/device-link-experiments.md`：实验记录方法与验证边界。
- `tools/source_inventory.py`：可复核的代码存量统计。

本次发布保留主机侧实验工具，不包含视觉板固件、模型或烧录工具。相机示例配置定义输入协议，不提供相机驱动或目标检测实现；外部视觉程序需要按协议提供事件与图像。手机和市售摄像头是后续接入方向，具体设备能否运行需检查其开放接口并实测。

## 通用设备检查

见 [USB、网络视频流、手机 ADB 与蓝牙 BLE 检查入口](docs/commodity-device-interfaces.md)。使用公开库进行单次观察，可用于后续断连前后对照。

## 运行与核验

安卓手机断连前后的调用检查见 [离线用例、运行命令与源码变更统计](docs/phone-checks.md)。可使用本机回环连接与模拟应答复测。

按组件 README 安装依赖并配置接口。先确认正常调用，再记录断连后的状态、失败信息及恢复后的新结果。默认超时和重启参数只是配置，不代表经过验证的恢复耗时或成功率。

完整 GCC 研究运行时与残差计算不属于本次发布范围。代码存量不等于某一个月的新增贡献量。运行 `python tools/source_inventory.py` 统计物理行和非空行，注释计入，文档、配置、模型和日志不计入。

## 来源与许可

本快照整理自作者的设备集成工程，源地址见 GitLink 的 `Zeshen/uagentos-realworld-device-harness`。本仓库采用独立快照历史，不包含原工程完整提交历史。复用组件的作者、许可证和 NOTICE 保留在对应目录；详见 LICENSE 和 NOTICE.md。

外围适配补充见 [手机登记、家居服务与 Android 应用桥接](uagentos-runtime/modules/hardware/README.md)，含设备输出流解析与离线软件检查。
