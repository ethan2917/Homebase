#!/bin/bash
# One-time setup for Your Spotify (your own year-round Spotify stats).
#   bash ~/homebase/scripts/setup-yourspotify.sh
# Reuses the Spotify app you made for the Music tab, serves Your Spotify over
# HTTPS through Tailscale (Spotify requires HTTPS sign-in addresses), adds a
# Homepage tile, and the nightly backup picks up its data. Safe to run again.
# Without Tailscale, serve ports 3010 (dashboard) and 3011 (server) through your own HTTPS
# reverse proxy and run:  YS_WEB_URL=https://stats.example.com YS_API_URL=https://stats-api.example.com bash setup-yourspotify.sh
set -e
HB="${HOMEBASE_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"   # the Homebase folder (this script lives in its scripts/)
HOMEBASE_DATA="$HB/data"
HOST_TZ="$(cat /etc/timezone 2>/dev/null || timedatectl show -p Timezone --value 2>/dev/null || echo UTC)"
NET="$(sed -n 's/^GARMIN_NETWORK=//p' "$HB/.env" 2>/dev/null | sed 's/[[:space:]]*#.*//; s/[[:space:]]*$//' | head -1)"
NET="${NET:-garmin-grafana_default}"   # Garmin-Grafana's Docker network (GARMIN_NETWORK in .env)
DIR="$HOME/your-spotify"
WEB_HTTPS=8446   # the dashboard
API_HTTPS=8447   # the server Spotify signs you in through

if [ -n "${YS_WEB_URL:-}" ] && [ -n "${YS_API_URL:-}" ]; then
  TS=0; WEB="${YS_WEB_URL%/}"; API="${YS_API_URL%/}"
elif command -v tailscale >/dev/null && tailscale status >/dev/null 2>&1; then
  TS=1
  HOST="$(tailscale status --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
  WEB="https://$HOST:$WEB_HTTPS"
  API="https://$HOST:$API_HTTPS"
else
  echo "Your Spotify needs HTTPS addresses, because Spotify only signs you in to https:// pages."
  echo "Either install Tailscale (and turn on HTTPS Certificates in its admin, DNS page) and run this again,"
  echo "or put ports 3010 and 3011 behind your own HTTPS proxy and run:"
  echo "  YS_WEB_URL=https://... YS_API_URL=https://... bash $0"
  exit 1
fi

# Spotify app keys: reuse the ones already in Homebase's .env
ENVS="$(docker inspect homebase --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null || true)"
SP_ID="$(echo "$ENVS" | sed -n 's/^SPOTIFY_CLIENT_ID=//p')"
SP_SECRET="$(echo "$ENVS" | sed -n 's/^SPOTIFY_CLIENT_SECRET=//p')"
if [ -z "$SP_ID" ] || [ -z "$SP_SECRET" ]; then
  read -r -p "Spotify Client ID: " SP_ID
  read -r -s -p "Spotify Client secret: " SP_SECRET; echo
fi

echo
echo "One step in your browser first:"
echo "  developer.spotify.com/dashboard > your app > Settings > Edit > Redirect URIs, add:"
echo
echo "     $API/oauth/spotify/callback"
echo
echo "  Click Add, then Save at the bottom."
read -r -p "Press Enter once it's saved... " _

# Raspberry Pi 5 runs current MongoDB; older Pis need the 4.4 line
MODEL="$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || true)"
case "$MODEL" in *"Pi 5"*) MONGO="mongo:7" ;; *) MONGO="mongo:4.4.18" ;; esac

echo "1/4 Starting Your Spotify ($MONGO)..."
mkdir -p "$DIR/db"
umask 077
cat > "$DIR/.env" <<EOF
SPOTIFY_PUBLIC=$SP_ID
SPOTIFY_SECRET=$SP_SECRET
EOF
umask 022
cat > "$DIR/docker-compose.yml" <<YML
services:
  server:
    image: yooooomi/your_spotify_server:latest
    container_name: your_spotify
    restart: unless-stopped
    depends_on: [mongo]
    ports:
      - "127.0.0.1:3011:8080"
    environment:
      API_ENDPOINT: $API
      CLIENT_ENDPOINT: $WEB
      CORS: $WEB
      SPOTIFY_PUBLIC: \${SPOTIFY_PUBLIC}
      SPOTIFY_SECRET: \${SPOTIFY_SECRET}
      MONGO_ENDPOINT: mongodb://mongo:27017/your_spotify
      TIMEZONE: $HOST_TZ
    mem_limit: 300m
  mongo:
    image: $MONGO
    container_name: your_spotify_db
    restart: unless-stopped
    command: ["--wiredTigerCacheSizeGB", "0.25"]
    volumes:
      - ./db:/data/db
    mem_limit: 400m
    networks: [default, homebase]   # lets the Music tab read your stats
  web:
    image: yooooomi/your_spotify_client:latest
    container_name: your_spotify_web
    restart: unless-stopped
    ports:
      - "127.0.0.1:3010:3000"
    environment:
      API_ENDPOINT: $API
    mem_limit: 100m

networks:
  homebase:
    external: true
    name: $NET
YML
(cd "$DIR" && docker compose pull -q && docker compose up -d)
# if the database was recreated, the server can keep a dead connection; restart it
sleep 5 && (cd "$DIR" && docker compose restart server >/dev/null)

if [ "$TS" = 1 ]; then
  echo "2/4 HTTPS through Tailscale..."
  sudo tailscale serve --bg --https=$WEB_HTTPS http://127.0.0.1:3010
  sudo tailscale serve --bg --https=$API_HTTPS http://127.0.0.1:3011
else
  echo "2/4 Using your own HTTPS addresses ($WEB, $API)"
fi

echo "3/4 Adding a Homepage tile..."
SVC="$HOME/homepage/config/services.yaml"
if [ -f "$SVC" ] && ! grep -q "Your Spotify" "$SVC"; then
  cp "$SVC" "$SVC.bak"
  cat >> "$SVC" <<YML

- Music:
    - Your Spotify:
        icon: spotify.png
        href: $WEB
        description: Listening stats
YML
  echo "   added"
else
  echo "   skipped (already there, or Homepage config not found)"
fi

echo "4/4 Connecting the Music tab's stats..."
echo '{"mongo": "mongodb://your_spotify_db:27017/your_spotify"}' | sudo tee "$HOMEBASE_DATA/yourspotify.json" >/dev/null
echo "   Nightly backup: included automatically by backup.sh"
echo
echo "Done. Open $WEB and tap Log in with Spotify."
echo "It records what you play from now on. To bring in your full history, see the setup guide."
