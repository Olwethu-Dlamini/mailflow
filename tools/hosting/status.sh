#!/usr/bin/env bash
# Is every customer up? One line each: the app's /healthz through the shared Caddy (with the
# customer's address), n8n's /healthz inside the customer's network, and their containers.
# Exits non-zero if anything fails, so cron or an uptime service can alert (docs/HOSTING.md):
#   */5 * * * * /opt/mailflow/tools/hosting/status.sh > /dev/null && curl -fsS -m 10 https://hc-ping.com/YOUR-UUID > /dev/null
# MAILFLOW_STATUS_INSECURE=1 skips the certificate check (only for Caddy's internal certificates, as
# in a test on .localhost addresses).
set -uo pipefail
# shellcheck source=tools/hosting/lib.sh
. "$(dirname "$0")/lib.sh"
need_tools

insecure=()
[ "${MAILFLOW_STATUS_INSECURE:-}" != 1 ] || insecure=(--insecure)
bad=0
if [ -z "$(proxy ps -q --status running caddy 2>/dev/null)" ]; then
  echo "caddy  FAIL: not running"
  bad=1
fi
for name in $(customer_names); do
  problems=()
  running=$(dc "$name" ps --status running --format '{{.Service}}' 2>/dev/null)
  for service in n8n mailflow; do
    grep -qx "$service" <<< "$running" || problems+=("$service not running")
  done
  if grep -qx mailflow <<< "$running"; then
    dc "$name" exec -T mailflow python -c \
      "import urllib.request; urllib.request.urlopen('http://n8n:5678/healthz', timeout=5)" >/dev/null 2>&1 \
      || problems+=("n8n /healthz does not answer")
  fi
  domain=$(env_get "$CUSTOMERS/$name/.env" MAILFLOW_DOMAIN)
  curl -fsS -o /dev/null -m 10 "${insecure[@]}" --resolve "$domain:$HTTPS_PORT:127.0.0.1" \
    "https://$domain:$HTTPS_PORT/healthz" 2>/dev/null || problems+=("https://$domain/healthz through Caddy does not answer")
  if [ ${#problems[@]} -eq 0 ]; then
    echo "$name  ok  https://$domain"
  else
    printf '%s  FAIL: %s\n' "$name" "$(IFS=';'; echo "${problems[*]}")"
    bad=1
  fi
done
exit "$bad"
