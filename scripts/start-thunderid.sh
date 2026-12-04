#!/bin/bash
# Start the demo ThunderID in the background and wait until every plane answers.
set -euo pipefail
source "$(dirname "$0")/env.sh"

LOG="$DEMO_ROOT/thunderid/thunderid.log"
(cd "$TID_HOME" && exec nohup ./start.sh) >> "$LOG" 2>&1 < /dev/null &   # appended: ./demo audit reads earlier events too

for _ in $(seq 1 120); do
  if curl -sk -f -o /dev/null "$TID_DP/health/readiness" &&
     curl -sk -f -o /dev/null "$TID_CP/health/readiness" &&
     curl -sk -f -o /dev/null "https://localhost:$AUTH_DP_PORT/health/readiness"; then
    echo "✅ ThunderID is up"
    echo "   Control Plane console  $TID_CP/console      ($ADMIN_USERNAME / $ADMIN_PASSWORD)"
    echo "   Data Plane console     $TID_DP/console      ($SERVICE_DESK_USERNAME / $SERVICE_DESK_PASSWORD)"
    echo "   Log                    $LOG"
    exit 0
  fi
  sleep 1
done
echo "❌ ThunderID did not come up. Last lines of $LOG:"; tail -30 "$LOG"; exit 1
