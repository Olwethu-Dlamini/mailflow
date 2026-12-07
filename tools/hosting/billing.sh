#!/usr/bin/env bash
# What to bill each customer: the people who can sign in to their MailFlow now (accounts that are not
# disabled; deleted accounts are gone), times the price per person, per month (docs/HOSTING.md).
#   tools/hosting/billing.sh 4.50          a table, at 4.50 per person
#   tools/hosting/billing.sh 4.50 --csv    the same for a spreadsheet
#   tools/hosting/billing.sh               at MAILFLOW_PRICE (hosting.env)
# A customer with a price of their own: MAILFLOW_PRICE=... in customers/NAME/.env. MAILFLOW_CURRENCY
# (hosting.env, like EUR) is shown in the headings. The count is of today: run it on the billing day.
# Exits 1 if a customer's people could not be counted (their app not running); the others are listed.
set -uo pipefail
# shellcheck source=tools/hosting/lib.sh
. "$(dirname "$0")/lib.sh"

csv=0
price=""
for arg in "$@"; do
  case $arg in
    --csv) csv=1 ;;
    -*) fail "usage: $SCRIPT [PRICE] [--csv]" ;;
    *) price=$arg ;;
  esac
done
price=${price:-${MAILFLOW_PRICE:-}}
money() { [[ $1 =~ ^[0-9]{1,6}(\.[0-9]{1,2})?$ ]]; }
[ -n "$price" ] || fail "no price: $SCRIPT PRICE, or MAILFLOW_PRICE in $HOSTING_DIR/hosting.env"
money "$price" || fail "the price $price is not an amount like 4 or 4.50."
currency=${MAILFLOW_CURRENCY:+ ($MAILFLOW_CURRENCY)}

rows=()
failed=""
for name in $(customer_names); do
  own=$(env_get "$CUSTOMERS/$name/.env" MAILFLOW_PRICE)
  if [ -n "$own" ] && ! money "$own"; then
    echo "$SCRIPT: $name: MAILFLOW_PRICE=$own in its .env is not an amount; skipped" >&2
    failed+=" $name"
    continue
  fi
  # email<TAB>name<TAB>flags per account, flags like "admin, disabled" (the app's `mailflow user list`).
  if ! list=$("$(dirname "$0")/customer.sh" "$name" exec -T mailflow mailflow user list 2>/dev/null); then
    echo "$SCRIPT: $name: could not count its people (is its app running? customer.sh $name ps)" >&2
    failed+=" $name"
    continue
  fi
  people=$(awk -F'\t' 'NF >= 2 && $3 !~ /(^|, )disabled(,|$)/ {n++} END {print n + 0}' <<< "$list")
  rows+=("$name $people ${own:-$price}")
done

# customer, people, price per person, monthly; then the totals.
report() {
  awk -v csv="$csv" -v cur="$currency" '
    { monthly = $2 * $3; people += $2; total += monthly
      line[NR] = sprintf(csv ? "%s,%d,%.2f,%.2f" : "%-31s %7d %12.2f %16.2f", $1, $2, $3, monthly) }
    END {
      if (csv) print "customer,people,price_per_person,monthly"
      else printf "%-31s %7s %12s %16s\n", "customer", "people", "per person", "monthly" cur
      for (i = 1; i <= NR; i++) print line[i]
      printf(csv ? "%s,%d,%s,%.2f\n" : "%-31s %7d %12s %16.2f\n", "total", people, "", total)
    }'
}
if [ ${#rows[@]} -gt 0 ]; then printf '%s\n' "${rows[@]}"; fi | report
[ -z "$failed" ] || fail "not counted:$failed"
