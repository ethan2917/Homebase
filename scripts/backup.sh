#!/usr/bin/env bash
# Nightly backup of the Pi's dashboards and data to Google Drive (via rclone).
# Run by cron:  30 3 * * * /home/YOU/homebase/scripts/backup.sh >> /home/YOU/homebase/backup.log 2>&1
#
# What's saved: InfluxDB (all Garmin data + logs), Grafana dashboards, Homebase history
# and settings, Homepage, Uptime Kuma, Wallos, Actual Budget, LubeLogger, Your Spotify and the Garmin-Grafana compose file.
# Not saved (on purpose): Garmin and Spotify login tokens.

set -uo pipefail

REMOTE="${BACKUP_REMOTE:-gdrive:PiBackups}"   # rclone remote:folder
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
HB="${HOMEBASE_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"   # the Homebase folder
HOME_DIR="${BACKUP_HOME:-$(dirname "$HB")}"            # where the other apps' folders live
PIH="$HB"
NTFY_TOPIC="${NTFY_TOPIC:-$(sed -n 's/^NTFY_TOPIC=//p' "$PIH/.env" 2>/dev/null | head -1)}"

STAMP="$(date +%Y-%m-%d_%H%M)"
WORK="$(mktemp -d /tmp/pibackup.XXXXXX)"
OUT="/tmp/pi-backup-$STAMP.tar.gz"
STATUS="$PIH/data/backup.json"
STEPS_OK=()
STEPS_FAIL=()

log() { echo "$(date '+%F %T') $*"; }
step() {  # step "name" command...
  local name="$1"; shift
  if "$@"; then STEPS_OK+=("$name"); else STEPS_FAIL+=("$name"); log "WARN: $name failed"; fi
}
notify() {
  [ -n "$NTFY_TOPIC" ] || return 0
  # Settings > Goals & alerts > Backup problems can turn these off
  grep -Eq '"alert_backup": *false' "$PIH/data/settings.json" 2>/dev/null && return 0
  curl -s -m 15 -H "Title: $1" -H "Tags: $2" -H "Priority: ${3:-3}" -d "$4" "https://ntfy.sh/$NTFY_TOPIC" >/dev/null || true
}
running() { docker ps --format '{{.Names}}' | grep -qx "$1"; }

log "backup starting -> $REMOTE"
mkdir -p "$WORK"

# 1. InfluxDB: portable backup of the GarminStats database
backup_influx() {
  running influxdb || return 1
  docker exec influxdb rm -rf /tmp/influx-backup &&
  docker exec influxdb influxd backup -portable -db GarminStats /tmp/influx-backup >/dev/null &&
  docker cp influxdb:/tmp/influx-backup "$WORK/influxdb" &&
  docker exec influxdb rm -rf /tmp/influx-backup
}
step "InfluxDB" backup_influx

# 2. Grafana dashboards and settings
backup_grafana() { running grafana && docker cp grafana:/var/lib/grafana/grafana.db "$WORK/grafana.db"; }
step "Grafana" backup_grafana

# 3. Homebase history, settings and code (without login tokens)
backup_homebase() {
  mkdir -p "$WORK/homebase" &&
  tar -C "$PIH" --exclude='data/garmin-tokens' --exclude='data/spotify.json' \
      --exclude='.deps' --exclude='*.log' -cf "$WORK/homebase/homebase.tar" .
}
step "Homebase" backup_homebase

# 4. Homepage config
[ -d "$HOME_DIR/homepage/config" ] && step "Homepage" cp -r "$HOME_DIR/homepage/config" "$WORK/homepage-config"

# 5. Uptime Kuma (monitors + notification settings)
backup_kuma() { running uptime-kuma && docker cp uptime-kuma:/app/data/kuma.db "$WORK/kuma.db"; }
running uptime-kuma && step "Uptime Kuma" backup_kuma

# 6. Wallos
[ -d "$HOME_DIR/wallos/db" ] && step "Wallos" cp -r "$HOME_DIR/wallos/db" "$WORK/wallos-db"

# 7. Garmin-Grafana settings (not its login tokens)
# Actual Budget (stopped for a moment so the copy is consistent)
backup_actual() { docker stop actual >/dev/null && cp -r "$HOME_DIR/actual/data" "$WORK/actual-data"; docker start actual >/dev/null; }
[ -d "$HOME_DIR/actual/data" ] && step "Actual Budget" backup_actual

# LubeLogger (vehicle log)
[ -d "$HOME_DIR/lubelogger/data" ] && step "LubeLogger" cp -r "$HOME_DIR/lubelogger/data" "$WORK/lubelogger-data"

# Your Spotify (database paused for a moment so the copy is consistent)
backup_ys() { docker stop your_spotify_db >/dev/null && cp -r "$HOME_DIR/your-spotify/db" "$WORK/your-spotify-db"; docker start your_spotify_db >/dev/null; }
[ -d "$HOME_DIR/your-spotify/db" ] && step "Your Spotify" backup_ys

[ -f "$HOME_DIR/garmin-grafana/compose.yml" ] && step "Garmin-Grafana config" cp "$HOME_DIR/garmin-grafana/compose.yml" "$WORK/garmin-grafana-compose.yml"

# Package and upload
tar -C "$WORK" -czf "$OUT" . && SIZE="$(du -h "$OUT" | cut -f1)" || SIZE="?"
UPLOAD_OK=0
if rclone copy "$OUT" "$REMOTE" --retries 3 --low-level-retries 5; then
  UPLOAD_OK=1
  rclone delete "$REMOTE" --min-age "${KEEP_DAYS}d" --include 'pi-backup-*.tar.gz' || true
fi
rm -rf "$WORK" "$OUT"

# Record the result for the touch screen's System tab
mkdir -p "$PIH/data"
FAILED="$(IFS=,; echo "${STEPS_FAIL[*]:-}")"
cat > "$STATUS" <<JSON
{"at": "$(date -Iseconds)", "ok": $([ $UPLOAD_OK = 1 ] && [ -z "$FAILED" ] && echo true || echo false), "uploaded": $([ $UPLOAD_OK = 1 ] && echo true || echo false), "size": "$SIZE", "failed": "$FAILED", "remote": "$REMOTE"}
JSON

if [ $UPLOAD_OK = 0 ]; then
  log "ERROR: upload to Google Drive failed"
  notify "Backup failed" "warning" 4 "Couldn't upload tonight's backup to Google Drive. Check ~/homebase/backup.log on the Pi."
  exit 1
elif [ -n "$FAILED" ]; then
  log "backup uploaded ($SIZE) but skipped: $FAILED"
  notify "Backup partly done" "warning" 3 "Uploaded ($SIZE), but these parts failed: $FAILED"
else
  log "backup done ($SIZE): ${STEPS_OK[*]}"
fi
