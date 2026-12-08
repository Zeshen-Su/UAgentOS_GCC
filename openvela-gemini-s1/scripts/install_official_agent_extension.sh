#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OPENVELA_ROOT="${1:-}"

if [[ -z "$OPENVELA_ROOT" ]]; then
  echo "Usage: $0 /path/to/openvela/root" >&2
  exit 2
fi

if [[ ! -d "$OPENVELA_ROOT" ]]; then
  echo "OpenVela root not found: $OPENVELA_ROOT" >&2
  exit 2
fi

AGENT_SRC="$PROJECT_ROOT/upstream_sources/packages_ai_agent"
AGENT_DST="$OPENVELA_ROOT/apps/packages_ai_agent"

if [[ ! -d "$AGENT_SRC" ]]; then
  echo "Missing official packages_ai_agent source at $AGENT_SRC" >&2
  exit 2
fi

mkdir -p "$OPENVELA_ROOT/apps" "$OPENVELA_ROOT/apps/external/gemini_s1_agent" \
         "$OPENVELA_ROOT/data/agent/skills"

if [[ ! -e "$AGENT_DST" ]]; then
  cp -a "$AGENT_SRC" "$AGENT_DST"
fi

cp "$PROJECT_ROOT/skills/gemini_s1_smart_home.md" \
   "$OPENVELA_ROOT/data/agent/skills/gemini_s1_smart_home.md"

cp "$PROJECT_ROOT/official_extension/gemini_s1_tools.c" \
   "$PROJECT_ROOT/official_extension/gemini_s1_tools.h" \
   "$OPENVELA_ROOT/apps/external/gemini_s1_agent/"

python3 "$PROJECT_ROOT/scripts/patch_openvela_agent_package.py" "$AGENT_DST" \
  --project-root "$PROJECT_ROOT"

cat > "$OPENVELA_ROOT/apps/external/gemini_s1_agent/README.md" <<'EOF'
# Gemini-S1 OpenVela Agent Extension

This directory contains the Gemini-S1 smart-home tool extension for the
official OpenVela AI Agent. Wire `gemini_register_smart_home_tools()` into the
Agent boot path after `tool_registry_init()` or include it as a small external
provider according to the board tree's application layout.

The skill file is copied to `data/agent/skills/gemini_s1_smart_home.md` so the
Agent can use the capability through natural language.
EOF

echo "Installed official AI Agent package and Gemini-S1 extension into:"
echo "  $OPENVELA_ROOT"
echo
echo "Next build step:"
echo "  Enable Application Configuration -> Packages -> Vela AI Agent"
echo "  Enable shell, network, desired channel, and Gemini-S1 board sensors."
