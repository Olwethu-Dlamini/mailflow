#!/usr/bin/env bash
# Install MailFlow on this server: n8n, the app and HTTPS, set up and connected. docs/SELF-HOSTING.md
# has the requirements and what happens next.
#
#   git clone https://github.com/Olwethu-Dlamini/mailflow && cd mailflow/install && ./install.sh
#
# It asks a few questions; each can also be given beforehand in the environment (for scripts):
#   MAILFLOW_DOMAIN   the address MailFlow will have, e.g. mail.example.com (its DNS must point here)
#   ORGANISATION      who runs this copy, shown on the privacy page
#   ADMIN_NAME, ADMIN_EMAIL   the first MailFlow admin (the password is asked, or ADMIN_PASSWORD)
#   MAILFLOW_TIME_ZONE        e.g. Europe/London
#   LABELS            support, office or hackathon: the label set the AI starts with
#   OLLAMA_URL        an Ollama server for a private AI (optional; else pick an AI in Settings)
#   MAILFLOW_IMAGE    the app's image (default: the latest release on GitHub)
#   HTTP_PORT, HTTPS_PORT     other ports than 80 and 443 (testing)
# Secrets are made here, written to .env and mailflow.env (readable only by you) and never printed,
# except n8n's owner password, which goes to n8n-owner-password.txt.
set -euo pipefail
cd "$(dirname "$0")"
REPO=$(cd .. && pwd)

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
fail() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }
ask() { # ask VAR "question" "default"
  local var=$1 question=$2 default=${3:-}
  if [ -z "${!var:-}" ]; then
    read -r -p "$question${default:+ [$default]}: " value
    printf -v "$var" '%s' "${value:-$default}"
  fi
  [ -n "${!var}" ] || fail "$var is needed."
}

command -v docker >/dev/null || fail "Docker is not installed (https://docs.docker.com/engine/install/)."
docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 is missing (the docker-compose-plugin package)."
command -v openssl >/dev/null || fail "openssl is missing."
# A second run would make new keys: n8n could no longer read its credentials. update.sh updates.
[ ! -e .env ] || fail "MailFlow is already installed here (install/.env exists). Use ./update.sh to update."

say "MailFlow install"
ask MAILFLOW_DOMAIN "Address for MailFlow (its DNS must point to this server), e.g. mail.example.com"
ask ORGANISATION "Your organisation's name (shown on the privacy page)"
ask ADMIN_NAME "Your name (the first MailFlow admin)"
ask ADMIN_EMAIL "Your email (your MailFlow sign-in, and n8n's owner)"
ask MAILFLOW_TIME_ZONE "Time zone" "$(cat /etc/timezone 2>/dev/null || echo UTC)"
ask LABELS "Labels to start with: support, office or hackathon" "support"
case "$LABELS" in support|office|hackathon) ;; *) fail "LABELS must be support, office or hackathon." ;; esac
OLLAMA_URL=${OLLAMA_URL-}
MAILFLOW_IMAGE=${MAILFLOW_IMAGE:-ghcr.io/olwethu-dlamini/mailflow:latest}
HTTP_PORT=${HTTP_PORT:-80}
HTTPS_PORT=${HTTPS_PORT:-443}
ORIGIN="https://$MAILFLOW_DOMAIN"
[ "$HTTPS_PORT" = 443 ] || ORIGIN="$ORIGIN:$HTTPS_PORT"

say "Making keys"
umask 077
owner_password=$(openssl rand -base64 24 | tr -d '/+=')
owner_hash=$(printf '%s\n' "$owner_password" | docker run --rm -i caddy:2 caddy hash-password)
printf '%s\n' "$owner_password" > n8n-owner-password.txt
cat > .env <<EOF
# Settings for docker-compose.yml, made by install.sh. Keep a copy: without N8N_ENCRYPTION_KEY,
# n8n cannot read its credentials.
MAILFLOW_DOMAIN=$MAILFLOW_DOMAIN
MAILFLOW_IMAGE=$MAILFLOW_IMAGE
MAILFLOW_TIME_ZONE=$MAILFLOW_TIME_ZONE
HTTP_PORT=$HTTP_PORT
HTTPS_PORT=$HTTPS_PORT
N8N_ENCRYPTION_KEY=$(openssl rand -hex 32)
N8N_OWNER_EMAIL=$ADMIN_EMAIL
N8N_OWNER_PASSWORD_HASH='$owner_hash'
EOF
cat > mailflow.env <<EOF
# The app's settings (app/.env.example), made by install.sh.
N8N_URL=http://n8n:5678
SITE_ORIGIN=$ORIGIN
TRUSTED_PROXY=${CADDY_IP:-172.30.57.10}
COOKIE_SECURE=true
DB_PATH=/data/mailflow.db
MAILFLOW_TIME_ZONE=$MAILFLOW_TIME_ZONE
MAILFLOW_SECRET_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
MAILFLOW_OPERATOR=$ORGANISATION
MAILFLOW_CONTACT=$ADMIN_EMAIL
EOF

say "Starting n8n"
docker compose pull --quiet n8n caddy  # the app's image is fetched when it first starts
docker compose up -d n8n

say "Setting n8n up (data table, workflows, keys)"
# In a one-off app container: it has the label sets, and n8n is reachable by name there.
N8N_OWNER_PASSWORD=$owner_password docker compose run --rm --no-deps -T -e N8N_OWNER_PASSWORD \
  -v "$REPO/n8n:/repo/n8n:ro" -v "$REPO/tools:/repo/tools:ro" --entrypoint python mailflow \
  /repo/tools/bootstrap_n8n.py --email "$ADMIN_EMAIL" --labels "$LABELS" ${OLLAMA_URL:+--ollama-url "$OLLAMA_URL"} >> mailflow.env

say "Starting MailFlow and HTTPS"
docker compose up -d
docker compose exec -T mailflow mailflow labels set --preset "$LABELS"

say "Your MailFlow admin account"
if [ -n "${ADMIN_PASSWORD:-}" ]; then
  printf '%s\n%s\n' "$ADMIN_PASSWORD" "$ADMIN_PASSWORD" | docker compose exec -T mailflow mailflow user add --email "$ADMIN_EMAIL" --name "$ADMIN_NAME" --admin
else
  echo "Choose a password (at least 12 characters):"
  docker compose exec mailflow mailflow user add --email "$ADMIN_EMAIL" --name "$ADMIN_NAME" --admin
fi

say "Done"
cat <<EOF
MailFlow:  $ORIGIN  (the certificate can take a minute the first time)
Sign in as $ADMIN_EMAIL, then in Settings:
  1. AI model: pick the AI that sorts your mail${OLLAMA_URL:+ (Ollama is already connected)}
  2. Mailboxes: add each mailbox the team answers
  3. Labels, Alerts, Team: as you need them
n8n, the engine: ssh -L 5678:localhost:5678 you@this-server, then http://localhost:5678
  owner $ADMIN_EMAIL, password in $(pwd)/n8n-owner-password.txt
Keep a copy of $(pwd)/.env and mailflow.env somewhere safe. Update later with ./update.sh
EOF
