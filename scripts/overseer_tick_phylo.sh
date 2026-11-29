#!/bin/bash
# Caffeinated Phylo Biomni Overseer Loop — mirrors scripts/overseer_tick_darkpool.sh
# Polls a live Biomni task via https://mcp.phylo.bio/mcp and emits AGENT_LOOP_TICK_phylo
# Run under: caffeinate -i bash scripts/overseer_tick_phylo.sh [TASK_URL_OR_ID] [INTERVAL_SEC]
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
TARGET="${1:-https://biomni.phylo.bio/projects/proj_0a834004bb/tasks/sess_880f18ddf7f1}"
INTERVAL="${2:-120}"
PYTHON_BIN="${REPO_ROOT}/.venv-backend/bin/python3"
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="python3"
fi

while true; do
  sleep "$INTERVAL"
  SNAP="$("$PYTHON_BIN" "$SCRIPT_DIR/slave_phylo_agent.py" --url "$TARGET" --inspect --json 2>/dev/null || echo '{"status":"poll_error"}')"
  TS="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "AGENT_LOOP_TICK_phylo {\"target\":\"$TARGET\",\"ts\":\"$TS\",\"snapshot\":$SNAP}"
done
