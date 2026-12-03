#!/usr/bin/env bash
# Back up every customer: n8n's and the app's volumes and the two settings files, to
# MAILFLOW_HOSTING_DIR/backups/NAME/, keeping the last MAILFLOW_BACKUP_KEEP (7). n8n and the app of
# one customer at a time stop for a few seconds (their databases are copied at rest).
# With MAILFLOW_BACKUP_COPY (an rsync target, e.g. backup@other-host:mailflow/) the backups folder is
# copied there afterwards; that side keeps what it has, so prune it there.
# For cron, e.g. every night at 03:15 (docs/HOSTING.md):
#   15 3 * * * /opt/mailflow/tools/hosting/backup-all.sh >> /var/log/mailflow-backup.log 2>&1
# Exits non-zero if any customer's backup failed (the others are still backed up).
set -uo pipefail
# shellcheck source=tools/hosting/lib.sh
. "$(dirname "$0")/lib.sh"
need_tools

failed=""
for name in $(customer_names); do
  date "+%F %T $name"
  if ! backup_customer "$name"; then
    failed+=" $name"
  fi
  dc "$name" start n8n mailflow || failed+=" $name(start)"
done
if [ -n "${MAILFLOW_BACKUP_COPY:-}" ]; then
  rsync -a "$BACKUPS/" "$MAILFLOW_BACKUP_COPY" || failed+=" copy-to-$MAILFLOW_BACKUP_COPY"
fi
[ -z "$failed" ] || fail "failed:$failed"
date "+%F %T all backed up"
