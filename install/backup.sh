#!/usr/bin/env bash
# Back up MailFlow installed with install.sh: n8n's and the app's data (the Docker volumes, as
# .tar.gz) and the two settings files, to backups/ next to this script. n8n and the app stop for a
# few seconds (their databases are copied at rest, as update.sh does) and start again.
#   ./backup.sh
# Keeps the newest MAILFLOW_BACKUP_KEEP (default 7) and removes older ones with their settings files.
# With MAILFLOW_BACKUP_COPY (an rsync target off this server, like backup@other-host:mailflow/, over
# SSH with a key of the user running this) backups/ is copied there afterwards; that side keeps what
# it has, so prune it there. Both can also be set in .env (cron passes no settings).
# Every night at 03:15, in the crontab of the user who installed MailFlow (crontab -e; docs/SELF-HOSTING.md):
#   15 3 * * * /home/you/mailflow/install/backup.sh >> /home/you/mailflow-backup.log 2>&1
# Exit codes: 0 done, 1 the backup failed, 3 the backup here is done but the off-server copy failed.
set -euo pipefail
cd "$(dirname "$0")"
fail() { printf 'backup.sh: %s\n' "$*" >&2; exit 1; }
[ -e .env ] || fail "MailFlow is not installed here; run ./install.sh"
setting() { sed -n "s/^$1=//p" .env | tail -n 1; }
keep=${MAILFLOW_BACKUP_KEEP:-$(setting MAILFLOW_BACKUP_KEEP)}
keep=${keep:-7}
copy=${MAILFLOW_BACKUP_COPY:-$(setting MAILFLOW_BACKUP_COPY)}
[[ $keep =~ ^[1-9][0-9]{0,3}$ ]] || fail "MAILFLOW_BACKUP_KEEP must be a whole number from 1."
project=${COMPOSE_PROJECT_NAME:-mailflow}  # docker-compose.yml's name; its volumes are PROJECT_n8n_data, ...
for volume in n8n_data mailflow_data; do  # a missing one would be made empty and backed up as such
  docker volume inspect "${project}_${volume}" >/dev/null 2>&1 || fail "no Docker volume ${project}_${volume}: is MailFlow running from here?"
done

mkdir -p backups
chmod 700 backups
# One backup at a time (a slow one and the next night's could overlap).
exec 9> backups/.lock
flock -n 9 || fail "another backup is running."

stamp=$(date +%Y%m%d-%H%M%S)
docker compose stop n8n mailflow
# Started again whatever happens below; a failed backup leaves MailFlow running and no half file.
trap 'rm -f backups/*.part; docker compose start n8n mailflow' EXIT
# Readable only by you (they hold the mail and the sealed logins), and yours, so the copy can read them.
for volume in n8n_data mailflow_data; do
  docker run --rm -v "${project}_${volume}:/from:ro" -v "$(pwd)/backups:/to" alpine \
    sh -c 'umask 077 && tar -czf "$1.part" -C /from . && chown "$2" "$1.part" && mv "$1.part" "$1"' \
    tar "/to/${volume}-${stamp}.tar.gz" "$(id -u):$(id -g)"
done
(umask 077 && cp .env "backups/env-${stamp}" && cp mailflow.env "backups/mailflow-env-${stamp}")
trap - EXIT
docker compose start n8n mailflow
echo "Backed up to backups/*-${stamp}*"

# The newest first: the date stamps sort by name.
printf '%s\n' backups/n8n_data-*.tar.gz | sort -r | tail -n +"$((keep + 1))" | while read -r old; do
  old=${old#backups/n8n_data-}
  old=${old%.tar.gz}
  rm -f "backups/n8n_data-$old.tar.gz" "backups/mailflow_data-$old.tar.gz" "backups/env-$old" "backups/mailflow-env-$old"
done

if [ -n "$copy" ]; then
  rsync -a --exclude .lock backups/ "$copy" || { echo "backup.sh: the copy to $copy failed; the backup here is complete." >&2; exit 3; }
  echo "Copied backups/ to $copy"
fi
