#!/usr/bin/env bash
# Is MailFlow up, seen from outside? For each address: GET /healthz must answer 200 with {"ok":true}
# (redirects are not followed), and an https address's certificate must stay valid for more than
# MAILFLOW_UPTIME_DAYS (14) days, so a renewal that stopped working is caught before it expires.
#   tools/uptime/check.sh https://mail.example.com https://acme.mailflow.example.com
# One line per address. Exits 0 when every address is fine, 1 when any is not, 2 on wrong use.
# Runs every 10 minutes on GitHub (.github/workflows/uptime.yml) or from cron on another host
# (docs/HOSTING.md, "Is everyone up?"). MAILFLOW_UPTIME_TIMEOUT: seconds per request (default 15).
set -uo pipefail

days=${MAILFLOW_UPTIME_DAYS:-14}
limit=${MAILFLOW_UPTIME_TIMEOUT:-15}
usage() { printf 'check.sh: %s\nusage: check.sh URL...\n' "$1" >&2; exit 2; }
[ $# -gt 0 ] || usage "no address given"
[[ $days =~ ^[0-9]{1,4}$ ]] || usage "MAILFLOW_UPTIME_DAYS must be a whole number"
[[ $limit =~ ^[1-9][0-9]{0,3}$ ]] || usage "MAILFLOW_UPTIME_TIMEOUT must be a whole number of seconds"
for tool in curl openssl timeout; do
  command -v "$tool" >/dev/null || usage "$tool is missing"
done

bad=0
for url in "$@"; do
  url=${url%/}
  base=${url%/healthz}
  problems=()
  note=""
  case $base in
    https://* | http://*) ;;
    *) printf 'FAIL  %s: not an http(s) address\n' "$url"; bad=1; continue ;;
  esac

  # The body, then the status on a line of its own (curl's own message, when it fails, after it).
  if ! out=$(curl -sS --max-time "$limit" --max-filesize 65536 -w '\n%{http_code}\n' "$base/healthz" 2>&1); then
    problems+=("no answer ($(grep -m1 '^curl:' <<< "$out" || echo "curl failed"))")
  else
    code=${out##*$'\n'}
    body=${out%$'\n'*}
    if [ "$code" != 200 ]; then
      problems+=("/healthz answered $code")
    elif ! [[ $body =~ ^[[:space:]]*\{[[:space:]]*\"ok\"[[:space:]]*:[[:space:]]*true[[:space:]]*\}[[:space:]]*$ ]]; then
      problems+=("/healthz did not say {\"ok\":true}: ${body:0:80}")
    fi
  fi

  if [[ $base == https://* ]]; then
    hostport=${base#https://}
    hostport=${hostport%%/*}
    host=${hostport%:*}
    port=443
    [ "$host" = "$hostport" ] || port=${hostport##*:}
    pem=$(timeout "$limit" openssl s_client -connect "$host:$port" -servername "$host" </dev/null 2>/dev/null | openssl x509 2>/dev/null)
    if [ -z "$pem" ]; then
      problems+=("no certificate read from $host:$port")
    else
      end=$(openssl x509 -noout -enddate <<< "$pem")
      end=${end#notAfter=}
      if openssl x509 -noout -checkend $((days * 86400)) <<< "$pem" >/dev/null; then
        if secs=$(date -d "$end" +%s 2>/dev/null); then  # GNU date; others show the date itself
          note="  (certificate valid $(( (secs - $(date +%s)) / 86400 )) more days)"
        else
          note="  (certificate valid until $end)"
        fi
      else
        problems+=("the certificate ends within $days days ($end)")
      fi
    fi
  fi

  if [ ${#problems[@]} -eq 0 ]; then
    printf 'ok    %s%s\n' "$url" "$note"
  else
    joined=$(printf '%s; ' "${problems[@]}")
    printf 'FAIL  %s: %s\n' "$url" "${joined%; }"
    bad=1
  fi
done
exit "$bad"
