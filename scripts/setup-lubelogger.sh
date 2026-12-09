#!/bin/bash
# One-time setup for LubeLogger (vehicle maintenance log).
#   bash ~/homebase/scripts/setup-lubelogger.sh
# Starts it in Docker on port 8085, adds a Homepage tile, and the nightly
# backup picks up its data. Safe to run again.
set -e
HB="${HOMEBASE_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"   # the Homebase folder (this script lives in its scripts/)
HOMEBASE_DATA="$HB/data"
HOST_TZ="$(cat /etc/timezone 2>/dev/null || timedatectl show -p Timezone --value 2>/dev/null || echo UTC)"
NET="$(sed -n 's/^GARMIN_NETWORK=//p' "$HB/.env" 2>/dev/null | sed 's/[[:space:]]*#.*//; s/[[:space:]]*$//' | head -1)"
NET="${NET:-garmin-grafana_default}"   # Garmin-Grafana's Docker network (GARMIN_NETWORK in .env)
DIR="$HOME/lubelogger"
PORT=8085

echo "1/3 Starting LubeLogger..."
mkdir -p "$DIR/data" "$DIR/keys"
cat > "$DIR/docker-compose.yml" <<YML
services:
  lubelogger:
    image: ghcr.io/hargata/lubelogger:latest
    container_name: lubelogger
    restart: unless-stopped
    environment:
      LC_ALL: en_US.UTF-8
      LANG: en_US.UTF-8
      TZ: $HOST_TZ
    volumes:
      - ./data:/App/data
      - ./keys:/root/.aspnet/DataProtection-Keys
    ports:
      - "$PORT:8080"
    mem_limit: 300m
    networks: [default, homebase]   # lets the touch screen's truck card read it

networks:
  homebase:
    external: true
    name: $NET
YML
(cd "$DIR" && docker compose pull -q && docker compose up -d)

IP="$(tailscale ip -4 2>/dev/null | head -1)"
URL="http://${IP:-raspberrypi}:$PORT"

echo "2/3 Adding a Homepage tile..."
SVC="$HOME/homepage/config/services.yaml"
if [ -f "$SVC" ] && ! grep -q "LubeLogger" "$SVC"; then
  cp "$SVC" "$SVC.bak"
  cat >> "$SVC" <<YML

- Garage:
    - LubeLogger:
        icon: lubelogger.png
        href: $URL
        description: Truck maintenance
YML
  echo "   added (old file saved as services.yaml.bak)"
else
  echo "   skipped (already there, or Homepage config not found)"
fi

echo "3/3 Connecting the truck card on the touch screen..."
echo '{"url": "http://lubelogger:8080", "api_key": ""}' | sudo tee "$HOMEBASE_DATA/truck.json" >/dev/null
echo "   Nightly backup: included automatically by backup.sh"
echo
echo "Done. Open $URL (Tailscale on). Add your vehicle, then log fuel and service."
echo "The truck card shows up on the Today screen once you've added your vehicle."
echo "If you turn on a login in LubeLogger later, make a Viewer API key in its settings"
echo "and put it in ~/homebase/data/truck.json as \"api_key\"."
