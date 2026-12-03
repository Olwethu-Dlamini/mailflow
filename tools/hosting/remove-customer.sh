#!/usr/bin/env bash
# Remove a customer: back up, take their address off Caddy, stop and remove their containers.
#   tools/hosting/remove-customer.sh NAME           keeps their volumes, and their settings in removed/
#   tools/hosting/remove-customer.sh NAME --purge   also deletes their volumes and settings
# It asks to type the name. Their backups in backups/NAME stay either way: delete them when the
# agreement with the customer says (docs/HOSTING.md, docs/DPA-TEMPLATE.md).
set -euo pipefail
# shellcheck source=tools/hosting/lib.sh
. "$(dirname "$0")/lib.sh"

[ $# -ge 1 ] && [ $# -le 2 ] || fail "usage: $SCRIPT NAME [--purge]"
NAME=$1
purge=${2:-}
[ -z "$purge" ] || [ "$purge" = --purge ] || fail "usage: $SCRIPT NAME [--purge]"
need_tools
DIR=$(customer_dir "$NAME")

echo "This removes $NAME ($(env_get "$DIR/.env" MAILFLOW_DOMAIN))${purge:+ and DELETES its data (volumes and settings)}."
read -r -p "Type $NAME to go on: " typed
[ "$typed" = "$NAME" ] || fail "not removed."

say "Backing up"
# A half-made customer (new-customer.sh stopped) may have nothing to back up yet.
if docker volume inspect "mailflow-${NAME}_mailflow_data" >/dev/null 2>&1; then
  backup_customer "$NAME"
else
  echo "$NAME has no app data yet; nothing to back up"
fi

say "Taking it off Caddy"
if [ -f "$HOSTING_DIR/caddy/sites/$NAME.caddy" ]; then
  mv "$HOSTING_DIR/caddy/sites/$NAME.caddy" "$DIR/site.caddy"
  reload_caddy
fi

say "Removing the containers${purge:+ and volumes}"
if [ -n "$purge" ]; then
  dc "$NAME" down -v --remove-orphans
  rm -rf "$DIR"
  echo "$NAME is gone. Its backups are still in $BACKUPS/$NAME."
else
  dc "$NAME" down --remove-orphans
  mkdir -p "$HOSTING_DIR/removed"
  to=$HOSTING_DIR/removed/$NAME-$(date +%Y%m%d-%H%M%S)
  mv "$DIR" "$to"
  echo "$NAME is stopped. Its volumes (mailflow-${NAME}_*) and settings ($to) are kept; backups in $BACKUPS/$NAME."
fi
