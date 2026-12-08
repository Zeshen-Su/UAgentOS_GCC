#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 /path/to/openvela/apps/uagentos_openvela_agent" >&2
  exit 2
fi

target="$1"
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

mkdir -p "$target"
cp "$repo_root/native_openvela/openvela_agent_main.c" "$target/"
cp "$repo_root/native_openvela/openvela_llm_backend.c" "$target/"
cp "$repo_root/native_openvela/openvela_llm_backend.h" "$target/"
cp "$repo_root/native_openvela/openvela_agent_bindings.c" "$target/"
cp "$repo_root/native_openvela/smart_home_tools.c" "$target/"
cp "$repo_root/native_openvela/smart_home_tools.h" "$target/"
cp "$repo_root/native_openvela/nuttx_app/Makefile" "$target/"
cp "$repo_root/native_openvela/nuttx_app/Kconfig" "$target/"

echo "installed OpenVela Agent app files to $target"
