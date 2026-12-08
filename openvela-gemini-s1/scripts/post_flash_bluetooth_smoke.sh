#!/usr/bin/env bash
set -euo pipefail
ADB="${ADB:-adb}"

echo "[1/6] ADB devices"
"$ADB" devices -l

echo "[2/6] Processes"
"$ADB" shell ps | grep -E "ai_agent|luncher_mini|bluetoothd|bt_recv|bt_fw" || true

echo "[3/6] Network"
"$ADB" shell ifconfig | sed -n '/wlan0/,/wlan1/p'

echo "[4/6] Bluetooth enable"
timeout 8 "$ADB" shell bttool enable || true

echo "[5/6] Bluetooth state"
timeout 8 "$ADB" shell bttool state || true

echo "[6/6] Recent Bluetooth/Agent log"
"$ADB" shell dmesg | grep -E "AI Agent|agent|bluetooth|bt_|BT|bttool|hci|zblue" | tail -160 || true
