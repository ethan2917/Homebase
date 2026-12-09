#!/bin/bash
# Connects the Money tab to Actual Budget and Wallos. Run once:
#   bash ~/homebase/scripts/setup-money.sh
# Needs Actual Budget already running (setup-actual.sh) with a budget created.
# Safe to run again, for example after changing your Actual password.
set -e
HB="${HOMEBASE_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"   # the Homebase folder (this script lives in its scripts/)
HOMEBASE_DATA="$HB/data"
NET="$(sed -n 's/^GARMIN_NETWORK=//p' "$HB/.env" 2>/dev/null | sed 's/[[:space:]]*#.*//; s/[[:space:]]*$//' | head -1)"
NET="${NET:-garmin-grafana_default}"   # Garmin-Grafana's Docker network (GARMIN_NETWORK in .env)
ADIR="$HOME/actual"

if [ ! -f "$ADIR/docker-compose.yml" ]; then
  echo "Actual Budget isn't set up yet. Run: bash ~/homebase/scripts/setup-actual.sh"
  exit 1
fi

echo "Three quick questions (nothing you type is shown on screen for the password):"
read -r -s -p "1. Your Actual Budget server password: " APW; echo
echo "2. Your budget's Sync ID. In Actual: Settings > Show advanced settings > Sync ID."
read -r -p "   Sync ID: " SYNC_ID
read -r -s -p "3. End-to-end encryption password, if you turned that on (press Enter if not): " E2E; echo
[ -n "$APW" ] && [ -n "$SYNC_ID" ] || { echo "Password and Sync ID are both needed."; exit 1; }

API_KEY="$(python3 -c 'import secrets;print(secrets.token_hex(24))')"

echo "Adding the Actual API helper..."
umask 077
cat > "$ADIR/.env" <<EOF
ACTUAL_PASSWORD=$APW
ACTUAL_API_KEY=$API_KEY
EOF
umask 022
cat > "$ADIR/docker-compose.yml" <<'YML'
services:
  actual:
    image: actualbudget/actual-server:latest
    container_name: actual
    restart: unless-stopped
    ports:
      - "127.0.0.1:5006:5006"   # reachable through the Tailscale HTTPS address
    volumes:
      - ./data:/data
    mem_limit: 300m

  # Small helper that lets Homebase read your budget and start bank syncs
  actual-api:
    image: jhonderson/actual-http-api:latest
    container_name: actual-api
    restart: unless-stopped
    depends_on: [actual]
    environment:
      ACTUAL_SERVER_URL: http://actual:5006/
      ACTUAL_SERVER_PASSWORD: ${ACTUAL_PASSWORD}
      API_KEY: ${ACTUAL_API_KEY}
    volumes:
      - ./api-data:/data
    networks: [default, homebase]
    mem_limit: 256m

networks:
  homebase:
    external: true
    name: garmin-grafana_default
YML
sed -i "s/name: garmin-grafana_default/name: $NET/" "$ADIR/docker-compose.yml"
(cd "$ADIR" && docker compose pull -q && docker compose up -d)

echo "Saving the connection for Homebase..."
python3 - "$API_KEY" "$SYNC_ID" "$E2E" <<'PY' | sudo tee "$HOMEBASE_DATA/money.json" >/dev/null
import json, sys
key, sync_id, e2e = sys.argv[1:4]
c = {"api_url": "http://actual-api:5007", "api_key": key, "sync_id": sync_id.strip()}
if e2e:
    c["encryption_password"] = e2e
print(json.dumps(c, indent=2))
PY
sudo chmod 600 "$HOMEBASE_DATA/money.json"

echo "Copying Wallos subscriptions every 10 minutes..."
WDB="$HOME/wallos/db/wallos.db"
if [ -f "$WDB" ]; then
  LINE="*/10 * * * * python3 $HB/scripts/copy-wallos.py $HOME $HOMEBASE_DATA"
  ( sudo crontab -l 2>/dev/null | grep -v 'wallos' ; echo "$LINE" ) | sudo crontab -
  sudo python3 "$HB/scripts/copy-wallos.py" "$HOME" "$HOMEBASE_DATA"
  echo "   done"
else
  echo "   Wallos database not found at $WDB, skipping (the budget still works)"
fi

echo "Checking the connection (about 20 seconds)..."
sleep 20
if docker exec homebase python -c "
import json, urllib.request
c = json.load(open('/app/reports/money.json'))
h = {'x-api-key': c['api_key']}
if c.get('encryption_password'): h['budget-encryption-password'] = c['encryption_password']
r = urllib.request.urlopen(urllib.request.Request(c['api_url'] + '/v1/budgets/' + c['sync_id'] + '/accounts', headers=h), timeout=60)
print('   Found', len(json.load(r).get('data', [])), 'accounts')
"; then
  echo
  echo "Done. Open the Money tab on the screen (gear > System > Reload screen first)."
  echo "Banks sync every morning at 6:00 AM. You'll get an alert if one needs attention."
else
  echo
  echo "Couldn't read the budget yet. Check the password and Sync ID, then run this again."
  echo "Helper logs: docker logs actual-api"
  exit 1
fi
