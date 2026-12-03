#!/usr/bin/env bash
# docker compose for one customer, with the files and settings tools/hosting uses (docs/HOSTING.md):
#   tools/hosting/customer.sh NAME ps
#   tools/hosting/customer.sh NAME logs --tail 50 mailflow
#   tools/hosting/customer.sh NAME exec mailflow mailflow user list
set -euo pipefail
# shellcheck source=tools/hosting/lib.sh
. "$(dirname "$0")/lib.sh"
[ $# -ge 2 ] || fail "usage: $SCRIPT NAME COMPOSE-COMMAND..."
customer_dir "$1" >/dev/null
dc "$@"
