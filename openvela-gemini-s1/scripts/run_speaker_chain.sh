#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEXT="${*:-OpenVela 管家正在通过设备织物调用房间音箱。}"

python3 "$ROOT/runtime/openvela_gateway.py" --execute-uagentos "让音箱播报 $TEXT"
