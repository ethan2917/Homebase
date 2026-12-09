#!/bin/bash
# Monthly app updates for the Pi. Pulls newer versions of each app's image and
# recreates only the apps that changed, keeping their settings and data.
# Sends a phone alert listing what was updated.
#
#   sudo bash ~/homebase/scripts/update-apps.sh            # update now
#   sudo bash ~/homebase/scripts/update-apps.sh --check    # only list available updates
#   sudo bash ~/homebase/scripts/update-apps.sh --install  # run on the first Sunday of each month, 4:15 AM
#
# Apps started with docker compose or as Portainer stacks are updated. Anything
# else (usually Portainer itself) is listed so you can update it by hand.
set -u
SELF="$(readlink -f "$0")"
CHECK=0
[ "${1:-}" = "--check" ] && CHECK=1

if [ "${1:-}" = "--install" ]; then
  LINE="15 4 * * 0 [ \"\$(date +\\%d)\" -le 07 ] && bash $SELF >> /var/log/pi-app-updates.log 2>&1"
  ( crontab -l 2>/dev/null | grep -v 'update-apps.sh' ; echo "$LINE" ) | crontab -
  echo "Scheduled: first Sunday of each month at 4:15 AM (after the 3:30 backup)."
  exit 0
fi
[ "$(id -u)" = 0 ] || { echo "Run with sudo: sudo bash $SELF"; exit 1; }

# ntfy topic from the Homebase container
TOPIC="$(docker inspect homebase --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n 's/^NTFY_TOPIC=//p')"
SERVER="$(docker inspect homebase --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n 's/^NTFY_SERVER=//p')"
SERVER="${SERVER:-https://ntfy.sh}"
# Portainer keeps its stacks inside its data volume
PV="$(docker volume inspect -f '{{.Mountpoint}}' portainer_data 2>/dev/null || true)"
# alerts are on unless turned off in Settings > Goals & alerts > System health
SETTINGS="$(dirname "$(dirname "$SELF")")/data/settings.json"
ALERTS=1
grep -Eq '"alert_system": *false' "$SETTINGS" 2>/dev/null && ALERTS=0

label() { docker inspect -f "{{index .Config.Labels \"$2\"}}" "$1" 2>/dev/null; }
host_path() {  # map Portainer's /data/... paths to the real folder on the Pi
  case "$1" in /data/*) [ -n "$PV" ] && echo "$PV${1#/data}" || echo "$1" ;; *) echo "$1" ;; esac
}

updated=(); failed=(); manual=(); available=()
echo "$(date '+%F %T') checking for app updates"
for c in $(docker ps --format '{{.Names}}'); do
  img="$(docker inspect -f '{{.Config.Image}}' "$c")"
  case "$img" in *@sha256:*) continue ;; esac   # pinned to an exact build on purpose
  old="$(docker inspect -f '{{.Image}}' "$c")"
  if ! docker pull -q "$img" >/dev/null 2>&1; then failed+=("$c (couldn't download)"); continue; fi
  new="$(docker image inspect -f '{{.Id}}' "$img")"
  [ "$old" = "$new" ] && continue
  available+=("$c")
  [ $CHECK = 1 ] && continue
  cfg="$(label "$c" com.docker.compose.project.config_files)"
  proj="$(label "$c" com.docker.compose.project)"
  svc="$(label "$c" com.docker.compose.service)"
  wd="$(label "$c" com.docker.compose.project.working_dir)"
  if [ -z "$cfg" ] || [ -z "$svc" ]; then manual+=("$c"); continue; fi
  cfg="$(host_path "${cfg%%,*}")"; wd="$(host_path "$wd")"
  envf=(); [ -f "$(dirname "$cfg")/stack.env" ] && envf=(--env-file "$(dirname "$cfg")/stack.env")
  if [ ! -f "$cfg" ]; then manual+=("$c"); continue; fi
  if docker compose -p "$proj" -f "$cfg" --project-directory "$wd" "${envf[@]}" up -d --no-deps "$svc" >/dev/null 2>&1; then
    updated+=("$c")
  else
    failed+=("$c")
  fi
done

if [ $CHECK = 1 ]; then
  [ ${#available[@]} -gt 0 ] && echo "Updates available: ${available[*]}" || echo "Everything is up to date."
  exit 0
fi
docker image prune -f >/dev/null 2>&1

msg=""
[ ${#updated[@]} -gt 0 ] && msg+="Updated: ${updated[*]}"$'\n'
[ ${#manual[@]} -gt 0 ] && msg+="Update by hand: ${manual[*]} (not started from a stack)"$'\n'
[ ${#failed[@]} -gt 0 ] && msg+="Problems: ${failed[*]}. Check them in Portainer."$'\n'
echo "${msg:-Everything was already up to date.}"
if [ -n "$TOPIC" ] && [ $ALERTS = 1 ] && [ -n "$msg" ]; then
  title="Pi apps updated"
  prio=2
  [ ${#failed[@]} -gt 0 ] && { title="Pi app updates: something needs a look"; prio=4; }
  curl -s -H "Title: $title" -H "Priority: $prio" -H "Tags: package" -d "$msg" "$SERVER/$TOPIC" >/dev/null || true
fi
