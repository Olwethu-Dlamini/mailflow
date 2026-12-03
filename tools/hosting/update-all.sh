#!/usr/bin/env bash
# Update every customer, one after the other, as install/update.sh does for one install: back up,
# fetch the new version, start it, and check that the app answers. Stops at the first customer that
# fails, and says which; the ones after it keep the version they had.
#   tools/hosting/update-all.sh            the latest release
#   tools/hosting/update-all.sh v1.2.0     a given release (a tag on GitHub)
set -eEuo pipefail
# shellcheck source=tools/hosting/lib.sh
. "$(dirname "$0")/lib.sh"
need_tools

version=${1:-latest}
version=${version#v}  # the release v1.2.0 is the image 1.2.0
[[ $version =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || fail "not a release tag: ${1:-}"
names=$(customer_names)
[ -n "$names" ] || fail "no customers in $CUSTOMERS."
# The compose files and the n8n workflows come from this checkout, for every customer.
git -C "$REPO" pull --ff-only --quiet || echo "$SCRIPT: could not update the scripts with git pull; the customers are still updated"
current=""
trap 'printf "\n%s: stopped at %s. Customers before it are on %s; it and the ones after are not done.\n" "$SCRIPT" "$current" "$version" >&2' ERR

for current in $names; do
  say "$current"
  env=$CUSTOMERS/$current/.env
  # A failed backup or pull starts the customer again on the version it had, then stops here.
  backup_customer "$current" || { dc "$current" start n8n mailflow; false; }
  image=$(env_get "$env" MAILFLOW_IMAGE)
  sed -i "s|^MAILFLOW_IMAGE=.*|MAILFLOW_IMAGE=${image%:*}:${version}|" "$env"
  if ! dc "$current" pull --quiet; then
    sed -i "s|^MAILFLOW_IMAGE=.*|MAILFLOW_IMAGE=${image}|" "$env"
    dc "$current" start n8n mailflow
    false
  fi
  dc "$current" up -d
  app_healthy "$current" 90 || { echo "$current: the app does not answer after the update; see: $(dirname "$0")/customer.sh $current logs mailflow" >&2; false; }
  echo "$current is now ${image%:*}:${version}"
done
trap - ERR
say "All customers are on $version"
