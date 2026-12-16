#!/usr/bin/env bash
# Démarre le serveur MCP ZBrush (pilote ZBrush 2026 ouvert via le pont :9879).
#
# Convention : « un MCP = un start-*-mcp.sh + un LaunchAgent + un module »
# (install-launchagents.sh, point_d_entree()). Au démarrage, le module pose
# ZBRUSH_PLUGIN_PATH dans la session launchd : un ZBrush ouvert depuis le Dock
# charge alors le pont integrations/zbrush/plugin/klody_zbrush_bridge.py.
#
# Usage:
#   ./scripts/start-zbrush-mcp.sh            # stdio
#   ./scripts/start-zbrush-mcp.sh --http     # HTTP :8106 (/mcp)

set -euo pipefail

TRANSPORT="${ZBRUSH_MCP_TRANSPORT:-stdio}"
PORT="${ZBRUSH_MCP_PORT:-8106}"
HOST="${ZBRUSH_MCP_HOST:-127.0.0.1}"

while [[ $# -gt 0 ]]; do
  case $1 in
    --http)  TRANSPORT="http"; shift ;;
    --port)  PORT="$2"; shift 2 ;;
    --host)  HOST="$2"; shift 2 ;;
    *) echo "Usage: $0 [--http] [--port <n>] [--host <addr>]"; exit 1 ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$SCRIPT_DIR"
if [[ -f "$SCRIPT_DIR/.venv/bin/activate" ]]; then
  # shellcheck disable=SC1091
  source "$SCRIPT_DIR/.venv/bin/activate"
fi

echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  KlodyZBrush MCP Server (ZBrush Live)"
echo "  Transport : $TRANSPORT"
[[ "$TRANSPORT" == "http" ]] && echo "  Adresse   : http://$HOST:$PORT"
echo "  Pont      : 127.0.0.1:${KLODY_ZBRUSH_BRIDGE_PORT:-9879} (plugin dans ZBrush)"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

ZBRUSH_MCP_TRANSPORT="$TRANSPORT" ZBRUSH_MCP_PORT="$PORT" ZBRUSH_MCP_HOST="$HOST" \
  exec python -m klody_mcp.zbrush_server
