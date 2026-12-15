#!/bin/bash
#
# Online backup of the SQLite database (safe while the service is running).
# Run nightly by agora-webhooks-backup.timer (installed by deploy.sh).
#
# Settings (environment, or defaults):
#   BACKUP_DIR        where backups go           (default: ~/backups/agora-webhooks, outside the repo)
#   BACKUP_KEEP_DAYS  days of backups to keep    (default: 7)
#   BACKUP_S3_URI     optional off-box copy, e.g. s3://my-bucket/agora-webhooks (needs the aws CLI)
#
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DB_FILE="${DB_FILE:-$APP_DIR/agora_webhooks.db}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/backups/agora-webhooks}"
BACKUP_KEEP_DAYS="${BACKUP_KEEP_DAYS:-7}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$BACKUP_DIR/agora_webhooks_$STAMP.db"

log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') backup: $*"; }

[ -f "$DB_FILE" ] || { log "database not found: $DB_FILE"; exit 1; }
mkdir -p "$BACKUP_DIR"

# In rollback-journal mode a long read blocks webhook writes; WAL avoids that.
# The app switches the database to WAL on startup.
MODE="$(sqlite3 "$DB_FILE" 'PRAGMA journal_mode;')"
if [ "$MODE" != "wal" ]; then
    log "journal_mode is '$MODE', not 'wal': refusing to back up (it would block webhook writes). Restart the service on the new code first."
    exit 1
fi

# Need roughly the DB size free (plus a margin) before starting.
NEED_KB=$(( $(du -k "$DB_FILE" | cut -f1) * 11 / 10 ))
FREE_KB=$(df -Pk "$BACKUP_DIR" | awk 'NR==2 {print $4}')
if [ "$FREE_KB" -lt "$NEED_KB" ]; then
    log "not enough free space in $BACKUP_DIR (need ${NEED_KB}KB, have ${FREE_KB}KB)"
    exit 1
fi

log "backing up $DB_FILE -> $OUT.gz"
sqlite3 "$DB_FILE" ".timeout 30000" ".backup '$OUT'"
CHECK="$(sqlite3 "$OUT" 'PRAGMA quick_check;')"
if [ "$CHECK" != "ok" ]; then
    log "integrity check failed on backup: $CHECK"
    rm -f "$OUT"
    exit 1
fi
gzip -f "$OUT"
log "done: $(du -h "$OUT.gz" | cut -f1)"

if [ -n "${BACKUP_S3_URI:-}" ]; then
    log "copying to $BACKUP_S3_URI"
    aws s3 cp --only-show-errors "$OUT.gz" "${BACKUP_S3_URI%/}/"
fi

find "$BACKUP_DIR" -name 'agora_webhooks_*.db.gz' -mtime +"$BACKUP_KEEP_DAYS" -print -delete | sed 's/^/removed old backup: /'
