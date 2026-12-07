#!/usr/bin/env bash
# MailFlow, everything in one go, on the host that runs the app (ai, for the owner's own copy).
# Run from your own account:
#   sudo bash deploy-all.sh            back up, update and check the app; optionally the nightly
#                                      backup and the proxy host (over SSH)
#   sudo bash deploy-all.sh rollback   put back the version and the data from before the last deploy
#
# Steps of a deploy:
#   1. pull the new version (nothing running changes yet) and note the version running now
#   2. back up the app's data with deploy/backup.sh (skipped on a first deploy)
#   3. deploy with deploy/ai-deploy.sh: build (or pull MAILFLOW_IMAGE), start, wait for healthy,
#      check the n8n key and the site
#   4. offer the nightly backup (/etc/cron.d/mailflow-backup), if it is not there yet
#   5. offer to update the proxy host over SSH with deploy/srv1-publish.sh (restarts its tunnel)
#   6. say how to roll back
#
# Settings, on the command line (sudo MAILFLOW_PROXY=srv1 bash deploy-all.sh): those of
# ai-deploy.sh (MAILFLOW_REPO, MAILFLOW_DIR, MAILFLOW_SITE, MAILFLOW_BIND, MAILFLOW_PORT,
# AUTOMATION_NETWORK, MAILFLOW_IMAGE) and backup.sh (MAILFLOW_BACKUP_DIR, MAILFLOW_BACKUP_KEEP,
# MAILFLOW_BACKUP_COPY), and:
#   MAILFLOW_PROXY       the proxy host's SSH name, as your own account reaches it (default srv1);
#                        "none" skips the question
#   MAILFLOW_HOST/_APP   passed to srv1-publish.sh (the public name, the app's address)
#   MAILFLOW_RAW         where a first deploy fetches ai-deploy.sh (default: the owner's GitHub repo)
set -euo pipefail

DIR=${MAILFLOW_DIR:-/opt/mailflow}
DIR=${DIR%/}
DEST=${MAILFLOW_BACKUP_DIR:-/var/backups/mailflow}
STATE=$DEST/last-deploy  # the version and backup from before the last deploy, for rollback
PROXY=${MAILFLOW_PROXY:-srv1}
CRON=/etc/cron.d/mailflow-backup
export MAILFLOW_DIR=$DIR MAILFLOW_BACKUP_DIR=$DEST

[ "$(id -u)" = 0 ] || { echo "Run with sudo: sudo bash $0"; exit 1; }
ME=${SUDO_USER:-}

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
ask() {  # ask "Question" default(y|n): true for yes
  local answer
  read -rp "$1 [$([ "$2" = y ] && echo Y/n || echo y/N)] " answer || answer=""
  answer=${answer:-$2}
  [[ $answer =~ ^[Yy] ]]
}
running() { [ "$(docker inspect -f '{{.State.Running}}' mailflow 2>/dev/null)" = true ]; }
setting() {  # setting NAME: its value in the app's .env, read as text, never run
  local value
  value=$(sed -n "s/^$1=//p" "$DIR/app/.env" | tail -n 1)
  value=${value%$'\r'}
  case $value in \"*\" | \'*\') value=${value:1:${#value}-2} ;; esac
  printf '%s\n' "$value"
}
healthy() {
  local state
  for _ in $(seq 1 30); do
    state=$(docker inspect -f '{{.State.Health.Status}}' mailflow 2>/dev/null || echo starting)
    [ "$state" = healthy ] && return 0
    sleep 2
  done
  return 1
}

rollback() {
  [ -f "$STATE" ] && [ ! -L "$STATE" ] || { echo "No $STATE: nothing recorded to roll back to."; exit 1; }
  local commit backup image
  commit=$(sed -n 's/^COMMIT=//p' "$STATE")
  backup=$(sed -n 's/^BACKUP=//p' "$STATE")
  image=$(sed -n 's/^IMAGE=//p' "$STATE")
  [[ $commit =~ ^[0-9a-f]{40}$ ]] || { echo "$STATE has no usable COMMIT line."; exit 1; }
  [[ $backup =~ ^[0-9]{8}-[0-9]{6}$ ]] || { echo "$STATE has no usable BACKUP line."; exit 1; }
  [ -z "$image" ] || [[ $image =~ ^[a-z0-9][a-z0-9._/:-]*@sha256:[0-9a-f]{64}$ ]] || { echo "$STATE has no usable IMAGE line."; exit 1; }
  local db=$DEST/mailflow-$backup.db env=$DEST/env-$backup
  [ -f "$db" ] && [ -f "$env" ] || { echo "The backup $backup is gone from $DEST."; exit 1; }

  echo "This puts back version ${commit:0:7} and the data from $backup."
  echo "Anything done in MailFlow since then (accounts, who has which email, notes) is lost;"
  echo "the emails themselves live in n8n and are not touched."
  ask "Roll back now?" n || exit 0
  say "Version ${commit:0:7}"
  git -C "$DIR" reset -q --hard "$commit"
  cd "$DIR/app"
  say "Data and settings from $backup"
  install -m 600 -o root -g root "$env" .env
  # The app as it ran then: the released image it ran (by digest), else the one the restored settings
  # name (MAILFLOW_IMAGE), else built from the old version's code, as before images were used.
  [ -n "$image" ] || image=$(setting MAILFLOW_IMAGE)
  if [ -n "$image" ]; then
    export MAILFLOW_IMAGE=$image
    docker image inspect "$image" >/dev/null 2>&1 || docker pull "$image"
  else
    unset MAILFLOW_IMAGE
  fi
  docker compose stop mailflow
  # Written by the app's own user; the newer database's -wal and -shm files must not be applied to it.
  docker compose run --rm --no-deps -T mailflow sh -c \
    'cat > /data/mailflow.db.new && rm -f /data/mailflow.db-wal /data/mailflow.db-shm && mv /data/mailflow.db.new /data/mailflow.db' \
    < "$db"
  say "Starting"
  if [ -n "$image" ]; then docker compose up -d --no-build; else docker compose up -d --build; fi
  healthy || { echo "Not healthy after a minute: docker compose logs mailflow"; exit 1; }
  docker compose ps
  echo
  echo "Rolled back. The next 'sudo bash deploy-all.sh' brings the newest version again."
}

deploy() {
  local before=""
  if [ -d "$DIR/.git" ]; then
    say "New version"
    before=$(git -C "$DIR" rev-parse HEAD)
    git -C "$DIR" pull --ff-only
    echo "Running now: ${before:0:7}; deploying: $(git -C "$DIR" log -1 --format='%h %s')"
  fi

  if [ -n "$before" ] && [ -f "$DIR/app/.env" ] && running; then
    say "Backup of the data now in use"
    # Exit 3: only the off-host copy failed (MAILFLOW_BACKUP_COPY); the backup here is complete.
    local backed=0
    (cd "$DIR/app" && bash deploy/backup.sh) || backed=$?
    [ "$backed" = 0 ] || [ "$backed" = 3 ] || exit "$backed"
    local newest image
    newest=$(find "$DEST" -maxdepth 1 -name 'mailflow-*.db' -type f | sort | tail -n 1)
    newest=${newest##*/mailflow-}
    # A released image (MAILFLOW_IMAGE) is recorded by its digest, for rollback to run exactly it
    # again; an image built here has no digest, and rollback builds the old version again.
    image=$(docker image inspect -f '{{if .RepoDigests}}{{index .RepoDigests 0}}{{end}}' \
      "$(docker inspect -f '{{.Image}}' mailflow)" 2>/dev/null || true)
    (umask 077 && { printf 'COMMIT=%s\nBACKUP=%s\n' "$before" "${newest%.db}"; [ -z "$image" ] || printf 'IMAGE=%s\n' "$image"; } > "$STATE.new")
    mv -f "$STATE.new" "$STATE"
  else
    echo "(no running MailFlow to back up: a first deploy)"
  fi

  say "Deploy"
  # The script just pulled (or, on a first deploy, the one it clones) does the rest.
  if [ -f "$DIR/app/deploy/ai-deploy.sh" ]; then
    bash "$DIR/app/deploy/ai-deploy.sh"
  else
    local tmp
    tmp=$(mktemp)
    curl -fsSL "${MAILFLOW_RAW:-https://raw.githubusercontent.com/Olwethu-Dlamini/mailflow/main}/app/deploy/ai-deploy.sh" -o "$tmp"
    bash "$tmp"
    rm -f "$tmp"
  fi

  if [ ! -f "$CRON" ]; then
    say "Nightly backup"
    if ask "Back up the app's data every night at 02:30 (keeps 14)?" y; then
      printf '30 2 * * * root bash %s/app/deploy/backup.sh >/var/log/mailflow-backup.log 2>&1\n' "$DIR" > "$CRON"
      chmod 644 "$CRON"
      echo "Added $CRON"
    fi
  fi

  if [ "$PROXY" != none ] && [ -n "$ME" ]; then
    say "Proxy host ($PROXY)"
    echo "Needed on a first deploy, and when deploy/srv1-publish.sh changed (git log -- app/deploy/srv1-publish.sh)."
    echo "It restarts the tunnel there: every site on it drops for a few seconds."
    if ask "Update $PROXY now over SSH (as $ME; sudo asks for your password there)?" n; then
      local script q_host q_app
      script=$(base64 -w0 < "$DIR/app/deploy/srv1-publish.sh")
      q_host=$(printf '%q' "${MAILFLOW_HOST:-}")
      q_app=$(printf '%q' "${MAILFLOW_APP:-}")
      # The script goes over the SSH connection itself: the copy that was just pulled here. sudo
      # dropped your SSH agent, so this signs in with a key in your own ~/.ssh on this host.
      sudo -u "$ME" ssh -t "$PROXY" \
        "t=\$(mktemp) && echo $script | base64 -d > \"\$t\" && sudo MAILFLOW_HOST=$q_host MAILFLOW_APP=$q_app bash \"\$t\"; s=\$?; rm -f \"\$t\"; exit \$s" \
        || { echo "The proxy update did not finish. On $PROXY itself, run:"
             echo "  wget -qO /tmp/srv1-publish.sh ${MAILFLOW_RAW:-https://raw.githubusercontent.com/Olwethu-Dlamini/mailflow/main}/app/deploy/srv1-publish.sh && sudo bash /tmp/srv1-publish.sh"; }
    fi
  fi

  say "Done"
  if [ -f "$STATE" ] && [ -n "$before" ]; then
    echo "If something is wrong: sudo bash $DIR/app/deploy/deploy-all.sh rollback"
    echo "(back to ${before:0:7} with the data from just before this deploy)."
  fi
  echo "Then in a browser: sign in, account menu > Integrations > Status."
}

case ${1:-deploy} in
  deploy) deploy ;;
  rollback) rollback ;;
  *) echo "Usage: sudo bash $0 [rollback]"; exit 1 ;;
esac
