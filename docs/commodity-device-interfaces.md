# 通用设备实验入口

`tools/device_probe.py` 复用公开库，提供独立的单次观察。它输出 JSON，适合在人工断连前后分别运行并保存结果。目前新增入口经过软件检查，尚未完成实体设备验证。

| 接口 | 使用的公开库 | 观察内容 |
| --- | --- | --- |
| 本机摄像头 / 网络视频流 | [OpenCV](https://github.com/opencv/opencv)，Apache-2.0 | 是否打开、是否返回可解码图像、图像尺寸 |
| 手机 ADB | [adbutils](https://github.com/openatx/adbutils)，MIT | 可见设备数量、指定设备状态 |
| 蓝牙 BLE | [Bleak](https://github.com/hbldh/bleak)，MIT | 连接与指定 GATT 特征读取结果 |

上游库通过依赖安装，不将上游源码算作本项目新增代码。许可证以所安装版本为准。

```bash
pip install -r tools/requirements-device-probes.txt
python tools/device_probe.py camera --index 0
python tools/device_probe.py camera --url-env CAMERA_STREAM_URL
python tools/device_probe.py adb
python tools/device_probe.py ble --address DEVICE_ADDRESS --characteristic CHARACTERISTIC_UUID
```

网络流地址放在本地环境变量 `CAMERA_STREAM_URL` 中。摄像头需要系统驱动或可访问的视频流，手机需要 ADB 服务与设备授权，BLE 需要设备公开的 GATT 特征定义。BLE 状态读取和视频传输是不同能力，这个入口不承诺通过蓝牙传输视频。

每次检查在单独进程中执行，达到配置期限后结束；该期限是实验工具参数。`observed` 表示完成一次观察，仍需查看内部字段，不能直接解释为任务成功。设备枚举不证明相机取帧成功，取到图像也不证明目标检测成功。

后续可基于这些入口选择普通 USB 摄像头、提供网络流的设备或手机进行实测，不要求购买指定开发板。这里没有新增检测算法，也没有给出未经实测的成功率。
