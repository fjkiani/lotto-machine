#!/bin/bash
# Longevity-style overseer: no Cursor API. Local wake only. Tight leash = 120s.
AGENT_URL="https://cursor.com/agents/bc-7dba024a-cbae-4443-a585-9404ab82a9fd"
while true; do
  sleep 120
  echo "AGENT_LOOP_TICK_darkpool {\"url\":\"$AGENT_URL\",\"action\":\"browser_leash_audit\",\"ts\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\"}"
done
