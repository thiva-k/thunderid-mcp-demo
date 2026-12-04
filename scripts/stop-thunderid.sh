#!/bin/bash
# Stop the demo ThunderID (only the processes on the demo ports).
source "$(dirname "$0")/env.sh"
for p in "$CP_PORT" "$DP_PORT" "$AUTH_DP_PORT"; do
  pids=$(lsof -ti "tcp:$p" -sTCP:LISTEN 2>/dev/null || true)
  [ -n "$pids" ] && kill -TERM $pids 2>/dev/null
done
sleep 1
echo "🛑 ThunderID stopped"
