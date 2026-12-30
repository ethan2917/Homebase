#!/bin/sh
# Keeps Homebase up to date from GitHub. Run it every few minutes from cron:
#
#   (crontab -l 2>/dev/null; echo "*/5 * * * * sh $HOME/homebase/scripts/self-update.sh") | crontab -
#
# It fetches the repo, and when there's a new version it installs it, installs any new Python
# packages, restarts the container if Python code changed, and checks Homebase still answers.
# If it doesn't, it puts the previous version back. Open screens reload themselves.
#
# Two ways to use it:
#   * You run Homebase from a clone of the repo (the normal setup): nothing to set.
#   * Your app files live somewhere else (copied there): set APP_DIR to that folder, and
#     ENTRY if the main file has another name. The clone stays in SRC and files are copied over.
#
# Settings (put them before "sh" in the crontab line if yours differ):
#   SRC=~/homebase  APP_DIR=(SRC/app)  ENTRY=homebase.py  CONTAINER=homebase  PORT=8095  BRANCH=main
# Your own settings belong in .env, or in local.env inside the app folder; updates never touch them.

SRC=${SRC:-$HOME/homebase}
APP_DIR=${APP_DIR:-$SRC/app}
ENTRY=${ENTRY:-homebase.py}
CONTAINER=${CONTAINER:-homebase}
PORT=${PORT:-8095}
BRANCH=${BRANCH:-main}
LOG=${LOG:-$HOME/homebase-update.log}
LOCK=/tmp/homebase-update.lock

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }

# one run at a time
exec 9>"$LOCK"
flock -n 9 || exit 0

cd "$SRC" 2>/dev/null || { log "no repo at $SRC"; exit 1; }
git fetch -q origin "$BRANCH" 2>>"$LOG" || { log "fetch failed (offline?)"; exit 0; }

OLD=$(git rev-parse HEAD)
NEW=$(git rev-parse "origin/$BRANCH")
COPY=0
[ "$(cd "$APP_DIR" && pwd -P)" != "$(cd "$SRC/app" && pwd -P)" ] && COPY=1
# first run in copy mode: install even if the clone is already current
FIRST=0
[ "$COPY" = 1 ] && [ ! -f "$APP_DIR/VERSION" ] && FIRST=1
[ "$OLD" = "$NEW" ] && [ "$FIRST" = 0 ] && exit 0
[ "$(git rev-parse -q --verify refs/homebase/skip)" = "$NEW" ] && exit 0  # this version failed before

install() {  # $1 = commit
  git reset -q --hard "$1" || return 1
  if [ "$COPY" = 1 ]; then
    # copy app files, leaving local.env, .deps, reports and anything else of yours alone
    for f in "$SRC"/app/*; do
      case "$(basename "$f")" in __pycache__|.deps|reports|local.env) continue ;; esac
      cp -r "$f" "$APP_DIR/"
    done
    [ "$ENTRY" != "homebase.py" ] && cp "$SRC/app/homebase.py" "$APP_DIR/$ENTRY"
  fi
  printf '%s\n%s\n%s\n' "$(git rev-parse HEAD)" "$(git log -1 --format=%cd --date=format:'%b %-d %-I:%M %p')" \
    "$(git log -1 --format=%s)" > "$APP_DIR/VERSION"
}

healthy() {
  i=0
  while [ $i -lt 12 ]; do  # up to a minute
    curl -fs -m 5 "http://localhost:$PORT/api/hub" >/dev/null 2>&1 && return 0
    sleep 5; i=$((i + 1))
  done
  return 1
}

CHANGED=$(git diff --name-only "$OLD" "$NEW" -- app/ 2>/dev/null)
log "updating $(echo "$OLD" | cut -c1-7) -> $(echo "$NEW" | cut -c1-7): $(git log -1 --format=%s "$NEW")"
install "$NEW" || { log "could not check out $NEW"; exit 1; }

if [ "$FIRST" = 1 ] || echo "$CHANGED" | grep -q 'requirements.txt'; then
  log "installing Python packages"
  docker exec "$CONTAINER" sh -c 'if [ -d /app/.deps ]; then pip install -q --no-cache-dir --target /app/.deps -r /app/requirements.txt; else pip install -q --no-cache-dir -r /app/requirements.txt; fi' >>"$LOG" 2>&1
fi

if [ "$FIRST" = 1 ] || echo "$CHANGED" | grep -q '\.py$\|requirements.txt'; then
  log "restarting $CONTAINER"
  docker restart "$CONTAINER" >/dev/null 2>>"$LOG"
fi

if healthy; then
  log "ok, now on $(echo "$NEW" | cut -c1-7)"
else
  log "Homebase didn't answer after the update, going back to $(echo "$OLD" | cut -c1-7)"
  install "$OLD"
  docker restart "$CONTAINER" >/dev/null 2>>"$LOG"
  healthy && log "back on $(echo "$OLD" | cut -c1-7)" || log "still not answering; check: docker logs --tail 50 $CONTAINER"
  # stay on the old version until a newer commit arrives
  git update-ref refs/homebase/skip "$NEW"
fi
