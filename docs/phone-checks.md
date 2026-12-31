# Android 断连前后的调用检查

对已接入的手机，分别检查设备是否在线、命令是否收到本次回执、应用列表查询是否返回有效内容。离线测试使用模拟 ADB 命令应答和本机 TCP 回环连接，无需连接手机。

## 离线复测

在仓库根目录使用 Python 3.13 和独立虚拟环境运行以下命令。

```sh
python -m pip install pytest PyYAML
cd uagentos-runtime
python -m pytest -q tests experiments/phone
```

在 [4712f4c](https://github.com/Zeshen-Su/UAgentOS_GCC/commit/4712f4c4c3eb43fb108deb5e175b5ec7d0af5d5b) 上共执行 46 项检查。以下各组按测试用例计数。

| 测试组 | 项数 | 检查内容 |
| --- | ---: | --- |
| 基础适配与输出流 | 5 | 登记、配置缺失、界面解析、传感器读数和状态去抖 |
| 手机通信 | 14 | 设备状态、当前请求回执、端口变化和超时 |
| 应用查询 | 7 | 设备可见性、空列表、超时和查询遭拒 |
| 指定设备查询 | 11 | 目标标识、异常返回和分段计时 |
| 单机断连对照 | 9 | 断连前后的结果差异、延迟返回和异常记录 |

在 `uagentos-runtime` 下运行以下用例，可以看到模拟手机重新上线后首次查询超时、后续查询成功的两个阶段。

```sh
python -m pytest -q -s experiments/phone/test_single_phone.py::test_online_does_not_imply_packages_returned
```

旧接口的外层成功标志表示设备发现已完成。应用查询超时会记录在具体设备的结果中。对照脚本保留历次查询状态，取得有效列表后再比对应用变化。模拟结果仅用于检查程序行为，实际手机上的响应时间需要另行测量。

## 源码变更复核

按 Python 源文件的物理行统计，包含测试、注释和空行。文档和配置文件不计入。下列命令从仓库根目录运行。

| 公开版本范围 | 增加 | 删除 | 内容 |
| --- | ---: | ---: | --- |
| [b5ec162 至 9956275](https://github.com/Zeshen-Su/UAgentOS_GCC/compare/b5ec162...9956275) | 103 | 0 | 设备检查入口 |
| [9956275 至 c56b545](https://github.com/Zeshen-Su/UAgentOS_GCC/compare/9956275...c56b545) | 540 | 0 | 外围适配与基础检查 |
| [c56b545 至 4712f4c](https://github.com/Zeshen-Su/UAgentOS_GCC/compare/c56b545...4712f4c) | 628 | 1 | 手机桥接、定向查询、单机对照和测试 |
| 合计 | 1,271 | 1 | 共 1,272 行改动 |

```sh
git diff --numstat b5ec162 c56b545 -- "*.py"
git diff --numstat c56b545 4712f4c -- "*.py"
git diff --shortstat b5ec162 4712f4c -- "*.py"
git show b5ec162:tools/source_inventory.py | python -c "import sys; print(len(sys.stdin.read().splitlines()))"
```

[源码统计工具](https://github.com/Zeshen-Su/UAgentOS_GCC/blob/b5ec162f7cd830a77f03d7f2ac1eb787d76cc2c2/tools/source_inventory.py) 共 51 行，已包含在首个公开快照中，单独核对文件行数。以上版本差异不含该工具，也不包含快照形成前的维护记录。
