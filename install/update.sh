#!/usr/bin/env bash
# Update MailFlow installed with install.sh: back up, then fetch and start the new version.
#   ./update.sh            the latest release
#   ./update.sh v1.2.0     a given release (a tag on GitHub)
# Backups (n8n and the app's data, as .tar.gz) go to backups/; the last 7 are kept. n8n and the app
# stop for the backup (their databases are copied at rest) and start again on the new version.
set -euo pipefail
cd "$(dirname "$0")"
[ -e .env ] || { echo "update.sh: MailFlow is not installed here; run ./install.sh" >&2; exit 1; }

version=${1:-latest}
version=${version#v}  # the release v1.2.0 is the image 1.2.0
stamp=$(date +%Y%m%d-%H%M%S)
mkdir -p backups
chmod 700 backups
docker compose stop n8n mailflow
for volume in n8n_data mailflow_data; do
  docker run --rm -v "mailflow_${volume}:/from:ro" -v "$(pwd)/backups:/to" alpine \
    tar -czf "/to/${volume}-${stamp}.tar.gz" -C /from .
done
cp .env "backups/env-${stamp}"
cp mailflow.env "backups/mailflow-env-${stamp}"
printf '%s\n' backups/n8n_data-*.tar.gz | sort -r | tail -n +8 | while read -r old; do  # newest first: the stamps sort by name
  rm -f "$old" "backups/mailflow_data-${old#backups/n8n_data-}"
done
echo "Backed up to backups/*-${stamp}*"

image=$(sed -n 's/^MAILFLOW_IMAGE=//p' .env)
sed -i "s|^MAILFLOW_IMAGE=.*|MAILFLOW_IMAGE=${image%:*}:${version}|" .env
git -C .. pull --ff-only --quiet || echo "update.sh: could not update the scripts with git pull; the app is still updated"
docker compose pull --quiet
docker compose up -d
echo "MailFlow is now ${image%:*}:${version}"
