#!/usr/bin/env bash
# Add a customer: their own n8n and MailFlow app (compose project mailflow-NAME), set up and connected,
# served by the shared Caddy at NAME.MAILFLOW_BASE_DOMAIN or at their own domain. docs/HOSTING.md.
#
#   tools/hosting/new-customer.sh NAME ADMIN_EMAIL [DOMAIN]
#
# NAME: lower-case letters, digits and dashes, starting with a letter (2 to 31 characters).
# A customer's own DOMAIN needs its DNS (A record, or a CNAME to NAME.MAILFLOW_BASE_DOMAIN) pointing
# here first: Caddy fetches its certificate as soon as the site is added.
# Optional, from the environment, as in install/install.sh:
#   ORGANISATION (default NAME; shown on the privacy page), ADMIN_NAME (default Admin),
#   ADMIN_PASSWORD (default: made here, written to admin-password.txt), MAILFLOW_TIME_ZONE (UTC),
#   LABELS (support, office or hackathon), OLLAMA_URL, MAILFLOW_IMAGE (the latest release).
# Secrets are written to the customer's folder (readable only by you) and never printed.
set -eEuo pipefail
# shellcheck source=tools/hosting/lib.sh
. "$(dirname "$0")/lib.sh"

[ $# -ge 2 ] && [ $# -le 3 ] || fail "usage: $SCRIPT NAME ADMIN_EMAIL [DOMAIN]"
NAME=$1
ADMIN_EMAIL=$2
DOMAIN=${3:-$NAME.$BASE_DOMAIN}
[[ $NAME =~ ^[a-z][a-z0-9-]{1,30}$ ]] || fail "NAME must be 2 to 31 lower-case letters, digits or dashes, starting with a letter."
[[ $ADMIN_EMAIL =~ ^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$ ]] || fail "$ADMIN_EMAIL is not an email address."
DOMAIN=${DOMAIN,,}
[[ $DOMAIN =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z0-9-]+$ ]] || fail "$DOMAIN is not a domain name."
ORGANISATION=${ORGANISATION:-$NAME}
ADMIN_NAME=${ADMIN_NAME:-Admin}
MAILFLOW_TIME_ZONE=${MAILFLOW_TIME_ZONE:-UTC}
LABELS=${LABELS:-support}
case "$LABELS" in support|office|hackathon) ;; *) fail "LABELS must be support, office or hackathon." ;; esac
OLLAMA_URL=${OLLAMA_URL-}
MAILFLOW_IMAGE=${MAILFLOW_IMAGE:-ghcr.io/olwethu-dlamini/mailflow:latest}

need_tools
command -v openssl >/dev/null || fail "openssl is missing."
DIR=$CUSTOMERS/$NAME
[ ! -e "$DIR" ] || fail "a customer called $NAME exists already ($DIR)."
# Volumes left by remove-customer.sh without --purge hold data sealed with that customer's old keys.
! docker volume inspect "mailflow-${NAME}_n8n_data" >/dev/null 2>&1 \
  || fail "the volumes of an earlier $NAME are still there (mailflow-${NAME}_*): remove them or pick another name."
for other in $(customer_names); do
  [ "$(env_get "$CUSTOMERS/$other/.env" MAILFLOW_DOMAIN)" != "$DOMAIN" ] || fail "$DOMAIN is already used by $other."
done
[ ! -e "$HOSTING_DIR/caddy/sites/$NAME.caddy" ] || fail "caddy/sites/$NAME.caddy exists already."

# The lowest free customer network PREFIX.N.0/24.
used=" "
for other in $(customer_names); do
  used+="$(env_get "$CUSTOMERS/$other/.env" MAILFLOW_SUBNET | cut -d. -f3) "
done
net=1
while [[ $used == *" $net "* ]]; do net=$((net + 1)); done
[ "$net" -le 254 ] || fail "no free network left under $SUBNET_PREFIX (MAILFLOW_SUBNET_PREFIX)."

say "Customer $NAME at https://$DOMAIN"
ensure_proxy
ORIGIN="https://$DOMAIN"
[ "$HTTPS_PORT" = 443 ] || ORIGIN="$ORIGIN:$HTTPS_PORT"
trap 'printf "\n%s: stopped. Look at the message above; to start again, clear it away with: %s/remove-customer.sh %s --purge\n" "$SCRIPT" "$(dirname "$0")" "$NAME" >&2' ERR

say "Making keys"
mkdir -p "$CUSTOMERS"
mkdir -m 700 "$DIR"
umask 077
owner_password=$(openssl rand -base64 24 | tr -d '/+=')
owner_hash=$(printf '%s\n' "$owner_password" | docker run --rm -i caddy:2 caddy hash-password)
printf '%s\n' "$owner_password" > "$DIR/n8n-owner-password.txt"
cat > "$DIR/.env" <<EOF
# Settings for install/docker-compose.yml + install/hosting.yml, made by tools/hosting/new-customer.sh.
# Keep a copy: without N8N_ENCRYPTION_KEY, n8n cannot read its credentials.
MAILFLOW_DOMAIN=$DOMAIN
MAILFLOW_IMAGE=$MAILFLOW_IMAGE
MAILFLOW_TIME_ZONE=$MAILFLOW_TIME_ZONE
MAILFLOW_SUBNET=$SUBNET_PREFIX.$net.0/24
N8N_IP=$SUBNET_PREFIX.$net.20
MAILFLOW_EDGE_ALIAS=mailflow-$NAME
N8N_ENCRYPTION_KEY=$(openssl rand -hex 32)
N8N_OWNER_EMAIL=$ADMIN_EMAIL
N8N_OWNER_PASSWORD_HASH='$owner_hash'
EOF
cat > "$DIR/mailflow.env" <<EOF
# The app's settings (app/.env.example), made by tools/hosting/new-customer.sh.
N8N_URL=http://n8n:5678
SITE_ORIGIN=$ORIGIN
TRUSTED_PROXY=$CADDY_IP
COOKIE_SECURE=true
DB_PATH=/data/mailflow.db
MAILFLOW_TIME_ZONE=$MAILFLOW_TIME_ZONE
MAILFLOW_SECRET_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
MAILFLOW_OPERATOR=$ORGANISATION
MAILFLOW_CONTACT=$ADMIN_EMAIL
EOF

say "Starting n8n"
dc "$NAME" pull --quiet n8n
dc "$NAME" up -d n8n

say "Setting n8n up (data table, workflows, keys)"
# In a one-off app container on this customer's network, so it reaches this customer's n8n only.
N8N_OWNER_PASSWORD=$owner_password dc "$NAME" run --rm --no-deps -T -e N8N_OWNER_PASSWORD \
  -v "$REPO/n8n:/repo/n8n:ro" -v "$REPO/tools:/repo/tools:ro" --entrypoint python mailflow \
  /repo/tools/bootstrap_n8n.py --email "$ADMIN_EMAIL" --labels "$LABELS" ${OLLAMA_URL:+--ollama-url "$OLLAMA_URL"} >> "$DIR/mailflow.env"

say "Starting MailFlow"
dc "$NAME" up -d
app_healthy "$NAME" || fail "the app did not start; see: $(dirname "$0")/customer.sh $NAME logs mailflow"
dc "$NAME" exec -T mailflow mailflow labels set --preset "$LABELS"

say "The admin account"
if [ -z "${ADMIN_PASSWORD:-}" ]; then
  ADMIN_PASSWORD=$(openssl rand -base64 18 | tr -d '/+=')
  printf '%s\n' "$ADMIN_PASSWORD" > "$DIR/admin-password.txt"
fi
printf '%s\n%s\n' "$ADMIN_PASSWORD" "$ADMIN_PASSWORD" \
  | dc "$NAME" exec -T mailflow mailflow user add --email "$ADMIN_EMAIL" --name "$ADMIN_NAME" --admin

say "Adding $DOMAIN to Caddy"
cat > "$HOSTING_DIR/caddy/sites/$NAME.caddy" <<EOF
# $NAME, made by tools/hosting/new-customer.sh. The app counts failed logins per visitor address;
# Caddy passes it on in the header the app reads from its trusted proxy, replacing any a visitor sent.
$DOMAIN {
	encode zstd gzip
	reverse_proxy mailflow-$NAME:8000 {
		header_up Cf-Connecting-IP {remote_host}
	}
}
EOF
chmod 644 "$HOSTING_DIR/caddy/sites/$NAME.caddy"
reload_caddy
trap - ERR

say "Done"
cat <<EOF
MailFlow:  $ORIGIN  (the certificate can take a minute the first time)
Sign in:   $ADMIN_EMAIL, password $([ -f "$DIR/admin-password.txt" ] && echo "in $DIR/admin-password.txt" || echo "as given in ADMIN_PASSWORD")
           Hand it over safely; they change it under their name -> Change password. Then Settings ->
           AI model and Mailboxes.
n8n:       ssh -L 5678:$SUBNET_PREFIX.$net.20:5678 you@this-server, then http://localhost:5678
           owner $ADMIN_EMAIL, password in $DIR/n8n-owner-password.txt
Keep a copy of $DIR/.env and mailflow.env somewhere safe (backup-all.sh copies them too).
EOF
