#!/bin/bash
# One-time setup for Actual Budget on the Pi.
#   bash ~/homebase/scripts/setup-actual.sh
# Starts Actual in Docker, serves it over HTTPS through Tailscale (Actual needs HTTPS),
# adds a Homepage tile and includes it in the nightly backup. Safe to run again.
set -e
DIR="$HOME/actual"
PORT_HTTPS=8443

echo "1/4 Starting Actual Budget..."
mkdir -p "$DIR/data"
cat > "$DIR/docker-compose.yml" <<'YML'
services:
  actual:
    image: actualbudget/actual-server:latest
    container_name: actual
    restart: unless-stopped
    ports:
      - "127.0.0.1:5006:5006"   # only reachable through the Tailscale HTTPS address
    volumes:
      - ./data:/data
    mem_limit: 300m
YML
(cd "$DIR" && docker compose pull -q && docker compose up -d)

echo "2/4 Turning on HTTPS through Tailscale..."
if ! sudo tailscale serve --bg --https=$PORT_HTTPS http://127.0.0.1:5006; then
  echo
  echo "Tailscale needs HTTPS certificates switched on (one click, once):"
  echo "  login.tailscale.com > DNS > enable MagicDNS and HTTPS Certificates"
  echo "Then run this script again."
  exit 1
fi
HOST="$(tailscale status --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
URL="https://$HOST:$PORT_HTTPS"

echo "3/4 Adding a Homepage tile..."
SVC="$HOME/homepage/config/services.yaml"
if [ -f "$SVC" ] && ! grep -q "Actual Budget" "$SVC"; then
  cp "$SVC" "$SVC.bak"
  cat >> "$SVC" <<YML

- Money:
    - Actual Budget:
        icon: actual-budget.png
        href: $URL
        description: Budget
YML
  echo "   added (old file saved as services.yaml.bak)"
else
  echo "   skipped (already there, or Homepage config not found)"
fi

echo "4/4 Nightly backup: included automatically by backup.sh"
echo
echo "Done. Open $URL on your phone or computer (Tailscale on)."
echo "First visit: choose a server password, then create your budget."
