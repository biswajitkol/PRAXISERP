#!/bin/bash
# Praxis ERP backup to Google Drive.   Usage: praxis-backup.sh full | files
#   full  = database backup + upload of backups + mirror of uploaded files (nightly)
#   files = mirror of uploaded files only (hourly: invoices and bills reach Drive quickly)
# Uploaded files are only ever COPIED to Drive, never deleted there, so Drive keeps a
# permanent audit copy even if a file is removed in the ERP.

MODE="${1:-full}"
BENCH="$HOME/frappe-bench"
SITE="erp.local"
REMOTE="gdrive:Praxis-ERP-Backups"
LOG="$HOME/backup.log"
export PATH="$HOME/.local/bin:$HOME/.nvm/versions/node/v24.24.0/bin:/usr/local/bin:/usr/bin:/bin"

say() { echo "$(date '+%Y-%m-%d %H:%M:%S')  $*" >> "$LOG"; }
fail() { say "FAILED: $*"; exit 1; }

# Only one run at a time
exec 9>"$HOME/.praxis-backup.lock"
flock -n 9 || { say "skipped: previous run still going"; exit 0; }

SITEDIR="$BENCH/sites/$SITE"
[ -d "$SITEDIR" ] || fail "site folder not found: $SITEDIR"

if [ "$MODE" = "full" ]; then
  say "full backup started"
  cd "$BENCH" || fail "cannot cd to bench"
  bench --site "$SITE" backup >> "$LOG" 2>&1 || fail "bench backup"
  rclone copy "$SITEDIR/private/backups" "$REMOTE/database" --log-file="$LOG" --log-level ERROR || fail "upload of database backup"
  # keep 14 days of backups on the server, 90 days in Drive
  find "$SITEDIR/private/backups" -type f -mtime +14 -delete
  rclone delete "$REMOTE/database" --min-age 90d --log-file="$LOG" --log-level ERROR
fi

rclone copy "$SITEDIR/private/files" "$REMOTE/files/private" --log-file="$LOG" --log-level ERROR || fail "upload of private files"
rclone copy "$SITEDIR/public/files"  "$REMOTE/files/public"  --log-file="$LOG" --log-level ERROR || fail "upload of public files"
say "$MODE backup OK"
