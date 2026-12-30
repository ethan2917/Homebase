#!/bin/sh
# Restarts the Actual Budget helper (actual-api) when Homebase reports it stuck.
# Homebase leaves a note in its reports folder when the helper returns a server error;
# this checks for it and restarts the helper at most once every 10 minutes.
#
# Install (runs every minute):
#   (crontab -l 2>/dev/null; echo "* * * * * sh $HOME/homebase/scripts/actual-watchdog.sh") | crontab -
#
# Settings (set before the command in the crontab line if yours differ):
#   HOMEBASE_CONTAINER=homebase  ACTUAL_API_CONTAINER=actual-api  HOMEBASE_PORT=8095

C=${HOMEBASE_CONTAINER:-homebase}
A=${ACTUAL_API_CONTAINER:-actual-api}
PORT=${HOMEBASE_PORT:-8095}
LAST=/tmp/actual-watchdog.last

docker exec "$C" sh -c 'test -f "${REPORT_DIR:-/app/reports}/actual-api-stuck"' 2>/dev/null || exit 0

now=$(date +%s)
if [ -f "$LAST" ] && [ $((now - $(cat "$LAST"))) -lt 600 ]; then
  exit 0  # restarted recently; give it time rather than looping
fi
echo "$now" > "$LAST"

logger -t homebase "actual-api looks stuck, restarting $A" 2>/dev/null
docker restart "$A" >/dev/null 2>&1
sleep 25
# ask Homebase to read the budget again; a good answer clears the note and refreshes the Money tab
curl -s "http://localhost:$PORT/api/money?force=1" >/dev/null 2>&1
