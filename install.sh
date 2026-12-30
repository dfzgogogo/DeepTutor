#!/usr/bin/env bash
set -euo pipefail

# Install DeepTutor for Antigravity into ~/.gemini/config/plugins/antigravity-deeptutor
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR="${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/antigravity-deeptutor"
PYTHON_BIN="${PYTHON:-python3}"

echo "==> Installing Python dependencies via ${PYTHON_BIN}..."
"${PYTHON_BIN}" -m pip install --upgrade -r "${SCRIPT_DIR}/requirements.txt"

echo "==> Copying plugin files to ${TARGET_DIR}..."
mkdir -p "${TARGET_DIR}"
for item in plugin.json mcp_config.json README.md USER_GUIDE.zh-CN.md LICENSE requirements.txt assets rules skills server; do
  if [ -e "${SCRIPT_DIR}/${item}" ]; then
    rm -rf "${TARGET_DIR:?}/${item}"
    cp -a "${SCRIPT_DIR}/${item}" "${TARGET_DIR}/${item}"
  fi
done
chmod +x "${TARGET_DIR}/server/deeptutor_mcp_server.py"

echo "==> Verifying MCP server tool registration..."
TOOL_COUNT="$("${PYTHON_BIN}" "${TARGET_DIR}/server/deeptutor_mcp_server.py" --list-tools | wc -l | tr -d ' ')"
echo "==> Installed successfully (${TOOL_COUNT} MCP tools registered)."
echo "    Plugin path: ${TARGET_DIR}"
echo "    Restart or open a new Antigravity conversation to start using DeepTutor."
