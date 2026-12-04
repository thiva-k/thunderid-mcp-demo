#!/bin/bash
# Stop the demo ThunderID (only the processes on the demo ports), and wait until the ports are free.
source "$(dirname "$0")/env.sh"
listeners() { for p in "$CP_PORT" "$DP_PORT" "$AUTH_DP_PORT"; do lsof -ti "tcp:$p" -sTCP:LISTEN 2>/dev/null; done; }
pids=$(listeners)
[ -n "$pids" ] && kill -TERM $pids 2>/dev/null
for _ in $(seq 1 30); do
  [ -z "$(listeners)" ] && { echo "🛑 ThunderID stopped"; exit 0; }
  sleep 0.5
done
pids=$(listeners)
[ -n "$pids" ] && kill -KILL $pids 2>/dev/null
sleep 1
[ -z "$(listeners)" ] && { echo "🛑 ThunderID stopped (forced)"; exit 0; }
echo "❌ ThunderID still holds a demo port: $(listeners | tr '\n' ' ')"; exit 1
