#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

python3 "$ROOT/runtime/smart_home_agent.py" --list-tools
python3 "$ROOT/runtime/smart_home_agent.py" "校准时间"
python3 "$ROOT/runtime/smart_home_agent.py" "打开客厅的灯"
python3 "$ROOT/runtime/smart_home_agent.py" "现在室温多少度"
python3 "$ROOT/runtime/smart_home_agent.py" "查询设备状态"
python3 "$ROOT/runtime/openvela_gateway.py" "列出当前所有设备端点"
python3 "$ROOT/runtime/openvela_gateway.py" "摄像头发现有人靠近时怎么办"
python3 "$ROOT/runtime/openvela_gateway.py" "让音箱播报 OpenVela 管家已接管设备织物"
python3 "$ROOT/runtime/openvela_gateway.py" "准备一张照片打印任务"
