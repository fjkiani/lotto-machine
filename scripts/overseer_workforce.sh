#!/bin/bash
# Unified Caffeinated Workforce Overseer — polls ALL active Cursor Cloud (bc-*) AND Phylo Biomni (sess_*) agents
# Emits AGENT_LOOP_TICK_workforce every INTERVAL seconds so Zo audits, prevents sandbagging, and immediately re-tasks idle workers.
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
INTERVAL="${1:-120}"
SDK_PY="${REPO_ROOT}/.venv-cursor-sdk/bin/python"

while true; do
  sleep "$INTERVAL"
  SNAP="$("$SDK_PY" "$SCRIPT_DIR/orchestrate_workforce.py" status --json 2>/dev/null || echo '{"status":"orchestrator_poll_error"}')"
  TS="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "AGENT_LOOP_TICK_workforce {\"ts\":\"$TS\",\"workforce\":$SNAP}"
done
