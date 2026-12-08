#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OPENVELA_ROOT="${OPENVELA_ROOT:?Set OPENVELA_ROOT to the OpenVela source tree}"
WIN_OUT_DIR="${WIN_OUT_DIR:-$PROJECT_ROOT/dist/windows}"
WIFI_SSID="${WIFI_SSID:-YOUR_WIFI_SSID}"
WIFI_PASSWORD="${WIFI_PASSWORD:-YOUR_WIFI_PASSWORD}"
IMAGE_NAME="${IMAGE_NAME:-gemini_s1_openvela_agent_uagentos.img}"

BOARD_CONFIG="vendor/allwinnertech/boards/r528/r528s3-gemini-s1/configs/nsh_minidisplay"
BOARD_DEFCONFIG="$OPENVELA_ROOT/$BOARD_CONFIG/defconfig"
AGENT_PACKAGE="$OPENVELA_ROOT/packages/ai_agent"
OFFICIAL_DEFCONFIG="$AGENT_PACKAGE/defconfigs/gemini-s1/gemini-s1_defconfig"
LICHEE_DIR="$OPENVELA_ROOT/vendor/allwinnertech/lichee"
PARTITION_FILE="$LICHEE_DIR/board/r528s3/gemini-s1_nand/configs/sys_partition.fex"
UDISK_DIR="$LICHEE_DIR/board/common/data/UDISK"
SOURCE_IMAGE="$LICHEE_DIR/out/r528s3/gemini-s1_nand/rtos_nuttx_r528s3-gemini-s1_uart0_128Mnand.img"
DIST_DIR="$PROJECT_ROOT/dist"

require_path() {
  local path="$1"
  if [[ ! -e "$path" ]]; then
    echo "Missing required path: $path" >&2
    exit 2
  fi
}

append_config_once() {
  local file="$1"
  local marker="$2"
  local block="$3"
  if ! grep -Fq "$marker" "$file"; then
    {
      printf '\n'
      printf '%s\n' "$marker"
      printf '%s\n' "$block"
    } >> "$file"
  fi
}

require_path "$OPENVELA_ROOT"
require_path "$AGENT_PACKAGE"
require_path "$OFFICIAL_DEFCONFIG"
require_path "$LICHEE_DIR"
require_path "$PARTITION_FILE"

echo "[1/8] Patch official packages_ai_agent with Gemini-S1 tools"
python3 "$PROJECT_ROOT/scripts/patch_openvela_agent_package.py" "$AGENT_PACKAGE" \
  --project-root "$PROJECT_ROOT"

echo "[2/8] Merge Agent options into the stock Gemini-S1 display defconfig"
cp -n "$BOARD_DEFCONFIG" "$BOARD_DEFCONFIG.before_ai_agent" 2>/dev/null || true

BASE_DEFCONFIG="$BOARD_DEFCONFIG.before_ai_agent"
if [[ ! -s "$BASE_DEFCONFIG" ]]; then
  BASE_DEFCONFIG="$BOARD_DEFCONFIG"
fi
cp "$BASE_DEFCONFIG" "$BOARD_DEFCONFIG"

set_config() {
  local file="$1"
  local key="$2"
  local value="$3"
  sed -i -E "/^${key}=|^# ${key} is not set$/d" "$file"
  printf '%s=%s\n' "$key" "$value" >> "$file"
}

unset_config() {
  local file="$1"
  local key="$2"
  sed -i -E "/^${key}=|^# ${key} is not set$/d" "$file"
  printf '# %s is not set\n' "$key" >> "$file"
}

append_config_once "$BOARD_DEFCONFIG" \
  "# UAgentOS/OpenVela Gemini-S1 contest node options" \
  'CONFIG_EXAMPLES_AI_AGENT_VELA=y
CONFIG_EXAMPLES_AI_AGENT_VELA_PROGNAME="ai_agent"
CONFIG_EXAMPLES_AI_AGENT_VELA_PRIORITY=100
CONFIG_EXAMPLES_AI_AGENT_VELA_STACKSIZE=32768
CONFIG_EXAMPLES_AI_AGENT_VELA_DATA_DIR="/data/agent"
CONFIG_EXAMPLES_AI_AGENT_VELA_NODE_ID="gemini-s1-home-agent"
CONFIG_EXAMPLES_AI_AGENT_VELA_NODE_DISPLAY_NAME="Gemini-S1 Home Agent"
CONFIG_EXAMPLES_AI_AGENT_VELA_SHELL_ALLOWLIST=y
CONFIG_AI_AGENT_NODE=y
CONFIG_AI_AGENT_MCP=y
CONFIG_AI_AGENT_MQTT=y
CONFIG_AI_AGENT_REST_API=y
CONFIG_BLUETOOTH_A2DP_SOURCE=y
CONFIG_BLUETOOTH_AVRCP_TARGET=y
CONFIG_BT_A2DP_SOURCE=y
CONFIG_BLUETOOTH_FRAMEWORK_SOCKET_IPC=y
CONFIG_BLUETOOTH_IPC_JOIN_LOOP=y
CONFIG_BLUETOOTH_SERVER=y
# CONFIG_AI_AGENT_FEISHU is not set
# CONFIG_AI_AGENT_WEIXIN is not set
# CONFIG_AI_AGENT_BLE_GATT is not set
# CONFIG_AI_AGENT_CAMERA is not set
# CONFIG_AI_AGENT_AUDIO_PREPROCESS is not set
CONFIG_EVENT_FD=y
CONFIG_FS_LITTLEFS=y
CONFIG_MBEDTLS_NET_C=y
CONFIG_NETUTILS_WEBCLIENT=y
CONFIG_OPENSSL_MBEDTLS_WRAPPER=y
CONFIG_SYSTEM_POPEN=y
CONFIG_LVX_USE_DEMO_MINI_MEMO=y'

# Preserve the known-good LCD/LVGL alignment from the stock minidisplay image.
# The upstream Agent defconfig uses 64-byte draw-buffer alignment, but on this
# Gemini-S1 display build luncher_mini aborts at lv_display_set_buffers().
set_config "$BOARD_DEFCONFIG" CONFIG_LV_DRAW_BUF_ALIGN 1
set_config "$BOARD_DEFCONFIG" CONFIG_MBEDTLS_NET_C y
set_config "$BOARD_DEFCONFIG" CONFIG_LIBC_LOCALE y
set_config "$BOARD_DEFCONFIG" CONFIG_EXAMPLES_AI_AGENT_VELA_DATA_DIR '"/data/agent"'
set_config "$BOARD_DEFCONFIG" CONFIG_AI_AGENT_REST_API y
set_config "$BOARD_DEFCONFIG" CONFIG_BLUETOOTH_A2DP_SOURCE y
set_config "$BOARD_DEFCONFIG" CONFIG_BLUETOOTH_AVRCP_TARGET y
set_config "$BOARD_DEFCONFIG" CONFIG_BT_A2DP_SOURCE y
set_config "$BOARD_DEFCONFIG" CONFIG_BLUETOOTH_FRAMEWORK_SOCKET_IPC y
set_config "$BOARD_DEFCONFIG" CONFIG_BLUETOOTH_IPC_JOIN_LOOP y
set_config "$BOARD_DEFCONFIG" CONFIG_BLUETOOTH_SERVER y
unset_config "$BOARD_DEFCONFIG" CONFIG_BLUETOOTH_FRAMEWORK_LOCAL
unset_config "$BOARD_DEFCONFIG" CONFIG_LIBM_LIBMCS
unset_config "$BOARD_DEFCONFIG" CONFIG_LIB_FFMPEG
unset_config "$BOARD_DEFCONFIG" CONFIG_LIB_PFW
unset_config "$BOARD_DEFCONFIG" CONFIG_MEDIA_FOCUS
unset_config "$BOARD_DEFCONFIG" CONFIG_MEDIA_SERVER
unset_config "$BOARD_DEFCONFIG" CONFIG_MEDIA_TOOL
unset_config "$BOARD_DEFCONFIG" CONFIG_AI_AGENT_BLE_GATT
unset_config "$BOARD_DEFCONFIG" CONFIG_AI_AGENT_FEISHU
unset_config "$BOARD_DEFCONFIG" CONFIG_AI_AGENT_WEIXIN
unset_config "$BOARD_DEFCONFIG" CONFIG_AI_AGENT_CAMERA
unset_config "$BOARD_DEFCONFIG" CONFIG_AI_AGENT_AUDIO_PREPROCESS
unset_config "$BOARD_DEFCONFIG" CONFIG_UTILS_IPERF2

echo "[3/8] Apply official Gemini-S1 audio/media fix script"
(cd "$OPENVELA_ROOT" && bash packages/ai_agent/fix_gemini_s1.sh)

echo "[4/8] Ensure NAND partition table fits the Agent-bearing nsh.fex"
cp -n "$PARTITION_FILE" "$PARTITION_FILE.before_ai_agent_partition" 2>/dev/null || true
perl -0pi -e 's/(name\s*=\s*sst\s*\n\s*size\s*=\s*)\d+/${1}32768/;
              s/(name\s*=\s*bootloader\s*\n\s*size\s*=\s*)\d+/${1}32768/;
              s/(name\s*=\s*usrdata\s*\n\s*size\s*=\s*)\d+/${1}395264/' \
  "$PARTITION_FILE"

mkdir -p "$OPENVELA_ROOT/vendor/allwinnertech/boards/r528/r528s3-gemini-s1/src/etc/ssh"
touch "$OPENVELA_ROOT/vendor/allwinnertech/boards/r528/r528s3-gemini-s1/src/etc/ssh/ssh_known_hosts"

echo "[4.5/8] Sync Gemini-S1 board runtime resources and build identity"
BOARD_SRC="$OPENVELA_ROOT/vendor/allwinnertech/boards/r528/r528s3-gemini-s1/src"
PROJECT_BOARD_SRC="$PROJECT_ROOT/upstream_sources/vendor_allwinnertech/boards/r528/r528s3-gemini-s1/src"
BUILD_ID_FILE="$BOARD_SRC/etc/uagentos_build_id"
BUILD_ID="uagentos-openvela-gemini-s1 $(date '+%Y-%m-%d %H:%M:%S %z')"

if [[ -f "$PROJECT_BOARD_SRC/etc/wifi/start_wifi.sh" ]]; then
  cp "$PROJECT_BOARD_SRC/etc/wifi/start_wifi.sh" "$BOARD_SRC/etc/wifi/start_wifi.sh"
fi

cat > "$BUILD_ID_FILE" <<EOF_BUILD_ID
$BUILD_ID
image=$IMAGE_NAME
project=$PROJECT_ROOT
openvela=$OPENVELA_ROOT
EOF_BUILD_ID

if ! grep -Fq 'RCRAWS += etc/uagentos_build_id' "$BOARD_SRC/Makefile"; then
  printf '\nRCRAWS += etc/uagentos_build_id\n' >> "$BOARD_SRC/Makefile"
fi

mkdir -p "$UDISK_DIR/etc/wifi"
cat > "$UDISK_DIR/etc/wifi/wapi.conf" <<EOF_WIFI_CONF
{
    "wlan0": {
        "mode": 2,
        "auth": 4,
        "cmode": 8,
        "alg": 3,
        "ssid": "$WIFI_SSID",
        "psk": "$WIFI_PASSWORD"
    }
}
EOF_WIFI_CONF

echo "[5/8] Build Gemini-S1 OpenVela Agent firmware"
(cd "$OPENVELA_ROOT" && \
  ./build.sh "$BOARD_CONFIG/" -e -Wno-error -j"$(nproc)")

echo "[6/8] Pack PhoenixSuit image"
mkdir -p "$UDISK_DIR/agent/skills" "$UDISK_DIR/agent/registry"
cp "$PROJECT_ROOT/skills/"*.md "$UDISK_DIR/agent/skills/"
cp "$PROJECT_ROOT/config/tool_registry.json" "$UDISK_DIR/agent/registry/"
cp "$PROJECT_ROOT/config/uagentos_endpoint_registry.json" "$UDISK_DIR/agent/registry/"
rm -f "$SOURCE_IMAGE"
set +e
(cd "$LICHEE_DIR" && \
  bash tools/scripts/pack_img.sh \
    -c sun8iw20p1 \
    -p rtos \
    -b r528s3-gemini-s1 \
    -o nuttx \
    -d uart0 \
    -s none \
    -m normal \
    -w none \
    -v none \
    -i none \
    -t "$LICHEE_DIR" \
    -f r528s3/gemini-s1_nand \
    -g r528s3/gemini-s1_nand)
pack_rc=$?
set -e

if [[ ! -s "$SOURCE_IMAGE" ]]; then
  echo "Pack did not produce image: $SOURCE_IMAGE" >&2
  echo "pack exit code was: $pack_rc" >&2
  exit 1
fi

if [[ ! "$SOURCE_IMAGE" -nt "$OPENVELA_ROOT/nuttx/nuttx" ]]; then
  echo "Pack produced a stale image older than the freshly built nuttx binary:" >&2
  stat -c '%y %s %n' "$OPENVELA_ROOT/nuttx/nuttx" "$SOURCE_IMAGE" >&2
  exit 1
fi

if [[ "$pack_rc" -ne 0 ]]; then
  echo "pack returned $pack_rc, but dragon produced a fresh PhoenixSuit image. Continuing after image validation."
fi

echo "[7/8] Copy image to project dist and Windows flash directory"
mkdir -p "$DIST_DIR" "$WIN_OUT_DIR"
cp "$SOURCE_IMAGE" "$DIST_DIR/$IMAGE_NAME"
cp "$SOURCE_IMAGE" "$WIN_OUT_DIR/$IMAGE_NAME"
sha256sum "$DIST_DIR/$IMAGE_NAME" > "$DIST_DIR/$IMAGE_NAME.sha256"
sha256sum "$WIN_OUT_DIR/$IMAGE_NAME" > "$WIN_OUT_DIR/$IMAGE_NAME.sha256"

cat > "$WIN_OUT_DIR/README_flash_this_image.txt" <<EOF
Gemini-S1 OpenVela Agent image

Use PhoenixSuit -> 一键刷机 -> select:
E:\\GEMINI-S1\\openvela_agent_build\\$IMAGE_NAME

Source image:
$SOURCE_IMAGE
EOF

echo "[8/8] Prepare PhoenixSuit image path"
bash "$PROJECT_ROOT/scripts/prepare_phoenixsuit_flash.sh" \
  -ImagePath "E:\\GEMINI-S1\\openvela_agent_build\\$IMAGE_NAME"

echo
echo "OpenVela Agent image ready:"
echo "  Windows: E:\\GEMINI-S1\\openvela_agent_build\\$IMAGE_NAME"
echo "  Project: $DIST_DIR/$IMAGE_NAME"
echo "  SHA256:  $(cut -d' ' -f1 "$DIST_DIR/$IMAGE_NAME.sha256")"
