# Shared by the hosting scripts (docs/HOSTING.md): one MailFlow per customer on this server, behind
# one Caddy. Sourced, not run.
#
# Layout under MAILFLOW_HOSTING_DIR (default /srv/mailflow):
#   hosting.env          optional settings for these scripts (the names below), read first
#   caddy/               the shared Caddy (compose project mailflow-proxy): Caddyfile, sites/NAME.caddy
#   customers/NAME/      one customer: .env, mailflow.env, n8n-owner-password.txt, admin-password.txt
#                        (compose project mailflow-NAME, from install/docker-compose.yml + install/hosting.yml)
#   backups/NAME/        that customer's backups; kept when the customer is removed
#   removed/NAME-STAMP/  a removed customer's settings (remove-customer.sh without --purge)
# shellcheck shell=bash disable=SC2034  # the settings below are used by the scripts that source this

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
HOSTING_DIR=${MAILFLOW_HOSTING_DIR:-/srv/mailflow}
# shellcheck disable=SC1091
[ ! -f "$HOSTING_DIR/hosting.env" ] || . "$HOSTING_DIR/hosting.env"
BASE_DOMAIN=${MAILFLOW_BASE_DOMAIN:-mailflow.22112002.xyz}  # NAME.BASE_DOMAIN unless a domain is given
HTTP_PORT=${HTTP_PORT:-80}
HTTPS_PORT=${HTTPS_PORT:-443}
# Docker's own address pools run out after about 30 networks, so every network here gets a fixed
# /24: the edge network (Caddy and every app) is PREFIX.0.0/24, customer N's own network PREFIX.N.0/24.
SUBNET_PREFIX=${MAILFLOW_SUBNET_PREFIX:-10.57}
CADDY_IP=$SUBNET_PREFIX.0.10  # each app believes the visitor's address only from here (TRUSTED_PROXY)
BACKUP_KEEP=${MAILFLOW_BACKUP_KEEP:-7}
CUSTOMERS=$HOSTING_DIR/customers
BACKUPS=$HOSTING_DIR/backups
SCRIPT=$(basename "$0")

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
fail() { printf '%s: %s\n' "$SCRIPT" "$*" >&2; exit 1; }

need_tools() {
  command -v docker >/dev/null || fail "Docker is not installed (https://docs.docker.com/engine/install/)."
  local version
  version=$(docker compose version --short 2>/dev/null) || fail "Docker Compose v2 is missing (the docker-compose-plugin package)."
  # install/hosting.yml takes n8n's port away with !reset, which Compose understands from 2.24.4.
  [ "$(printf '%s\n' 2.24.4 "${version#v}" | sort -V | head -n1)" = 2.24.4 ] \
    || fail "Docker Compose $version is too old; 2.24.4 or later is needed (Docker's own packages have it)."
}

env_get() { # env_get FILE KEY: a value from a KEY=value file
  sed -n "s/^$2=//p" "$1" | head -n1
}

customer_names() { # every customer, one name per line
  local dir
  for dir in "$CUSTOMERS"/*/; do
    [ -f "$dir.env" ] && basename "$dir"
  done
  return 0
}

customer_dir() { # customer_dir NAME: its folder, or stop
  [ -f "$CUSTOMERS/$1/.env" ] || fail "no customer called $1 (in $CUSTOMERS)."
  printf '%s\n' "$CUSTOMERS/$1"
}

dc() { # dc NAME ARGS...: docker compose for one customer
  local name=$1
  shift
  docker compose --project-directory "$CUSTOMERS/$name" -p "mailflow-$name" \
    -f "$REPO/install/docker-compose.yml" -f "$REPO/install/hosting.yml" "$@"
}

proxy() { # proxy ARGS...: docker compose for the shared Caddy
  docker compose --project-directory "$HOSTING_DIR/caddy" -p mailflow-proxy "$@"
}

ensure_proxy() { # make the shared Caddy's folder the first time, and start it if it is not running
  local dir=$HOSTING_DIR/caddy
  if [ ! -f "$dir/docker-compose.yml" ]; then
    mkdir -p "$dir/sites"
    cp "$REPO/tools/hosting/proxy/docker-compose.yml" "$REPO/tools/hosting/proxy/Caddyfile" "$dir/"
    cat > "$dir/.env" <<EOF
# Settings for the shared Caddy, made by tools/hosting (docs/HOSTING.md).
HTTP_PORT=$HTTP_PORT
HTTPS_PORT=$HTTPS_PORT
EDGE_SUBNET=$SUBNET_PREFIX.0.0/24
CADDY_IP=$CADDY_IP
EOF
  fi
  [ -n "$(proxy ps -q --status running caddy)" ] || proxy up -d --quiet-pull
}

reload_caddy() { # takes the sites in caddy/sites without a restart: other customers stay connected
  proxy exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
}

app_healthy() { # app_healthy NAME [SECONDS]: the app answers /healthz inside its container
  local name=$1 until=$((SECONDS + ${2:-60}))
  until dc "$name" exec -T mailflow python -c \
    "import urllib.request; urllib.request.urlopen('http://localhost:8000/healthz', timeout=5)" >/dev/null 2>&1; do
    [ "$SECONDS" -lt "$until" ] || return 1
    sleep 2
  done
}

backup_customer() { # backup_customer NAME: stops n8n and the app, copies both volumes and the settings
  # Every step checks itself: backup-all.sh calls this where `set -e` does not apply.
  local name=$1 dir to stamp volume old
  dir=$(customer_dir "$name") || return
  to=$BACKUPS/$name
  stamp=$(date +%Y%m%d-%H%M%S)
  mkdir -p "$to" && chmod 700 "$BACKUPS" "$to" || return
  # Their databases (SQLite) are copied at rest, as update.sh does; the caller starts them again.
  dc "$name" stop n8n mailflow || return
  for volume in n8n_data mailflow_data; do
    docker run --rm -v "mailflow-${name}_${volume}:/from:ro" -v "$to:/to" alpine \
      tar -czf "/to/${volume}-${stamp}.tar.gz" -C /from . || return
  done
  (umask 077 && cp "$dir/.env" "$to/env-${stamp}" && cp "$dir/mailflow.env" "$to/mailflow-env-${stamp}") || return
  # The newest first: the date stamps sort by name.
  printf '%s\n' "$to"/n8n_data-*.tar.gz | sort -r | tail -n +"$((BACKUP_KEEP + 1))" | while read -r old; do
    old=${old##*/n8n_data-}
    rm -f "$to/n8n_data-$old" "$to/mailflow_data-$old" "$to/env-${old%.tar.gz}" "$to/mailflow-env-${old%.tar.gz}"
  done
  echo "$name: backed up to $to/*-${stamp}*"
}
