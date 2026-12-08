#!/usr/bin/env bash
# TASK-08 MySQL 8 full backup with binlog coordinates (P2.11 production backup).
#
# Linux/POSIX counterpart of backup_mysql.ps1. Consistent full logical dump +
# binlog position, gzip, optional encryption (gpg / openssl AES-256), offline
# SHA-256 verification via verify_backup.py, GFS retention, offsite copy, alerting.
#
# Usage:
#   MYSQL_PWD=... ./backup_mysql.sh --user root --database crossborder --backup-dir /var/backups/mysql \
#       --encryption gpg --gpg-recipient ops@example.com --offsite /mnt/offsite/mysql
#
# Env:
#   MYSQL_PWD                 password (preferred over --password)
#   BACKUP_ALERT_WEBHOOK      POST JSON on failure
#   BACKUP_OPENSSL_PASS_FILE  file containing openssl passphrase
#   CB_PYTHON                 python interpreter (needs no DB driver; used for verify_backup.py)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

HOST=127.0.0.1; PORT=3306; USER=root; DATABASE=crossborder
BACKUP_DIR="${CB_BACKUP_DIR:-$REPO_ROOT/.backups}"
ENCRYPTION=none; GPG_RECIPIENT=""; OPENSSL_KEY_FILE="${BACKUP_OPENSSL_PASS_FILE:-}"
DAILY=7; WEEKLY=4; MONTHLY=6; OFFSITE=""
PYTHON="${CB_PYTHON:-$(command -v python3 || command -v python || true)}"
NO_VERIFY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --host) HOST="$2"; shift 2;;
    --port) PORT="$2"; shift 2;;
    --user) USER="$2"; shift 2;;
    --password) MYSQL_PWD="$2"; shift 2;;
    --database) DATABASE="$2"; shift 2;;
    --backup-dir) BACKUP_DIR="$2"; shift 2;;
    --encryption) ENCRYPTION="$2"; shift 2;;
    --gpg-recipient) GPG_RECIPIENT="$2"; shift 2;;
    --openssl-key-file) OPENSSL_KEY_FILE="$2"; shift 2;;
    --daily) DAILY="$2"; shift 2;;
    --weekly) WEEKLY="$2"; shift 2;;
    --monthly) MONTHLY="$2"; shift 2;;
    --offsite) OFFSITE="$2"; shift 2;;
    --python) PYTHON="$2"; shift 2;;
    --no-verify) NO_VERIFY=1; shift;;
    -h|--help) sed -n '1,25p' "$0"; exit 0;;
    *) echo "[backup] unknown arg: $1" >&2; exit 2;;
  esac
done

log() { echo "[backup] $*"; }
alert() {
  local msg="$1"
  if [ -n "${BACKUP_ALERT_WEBHOOK:-}" ]; then
    curl -sS -m 10 -X POST -H 'Content-Type: application/json' \
      --data "{\"service\":\"mysql-backup\",\"status\":\"failed\",\"message\":\"${msg//\"/\\\"}\"}" \
      "$BACKUP_ALERT_WEBHOOK" >/dev/null 2>&1 || log "alert webhook failed"
  else
    log "WARN no BACKUP_ALERT_WEBHOOK set; alert not sent: $msg"
  fi
}

BACKUP_ID="${DATABASE}-$(date -u +%Y%m%dT%H%M%SZ)"
MANIFEST="$BACKUP_DIR/$BACKUP_ID.manifest.json"
export MYSQL_PWD="${MYSQL_PWD:-}"

on_error() {
  local msg="$1"
  log "RESULT: FAILED - $msg"
  mkdir -p "$BACKUP_DIR" 2>/dev/null || true
  echo "$msg" > "$BACKUP_DIR/$BACKUP_ID.FAILED.txt" 2>/dev/null || true
  alert "mysql backup $BACKUP_ID failed: $msg"
  exit 1
}

mkdir -p "$BACKUP_DIR"
[ -x "$PYTHON" ] || command -v "$PYTHON" >/dev/null 2>&1 || on_error "python not found (set CB_PYTHON)"
command -v mysqldump >/dev/null 2>&1 || on_error "mysqldump not found"

log "backup_id=$BACKUP_ID db=$DATABASE server=$HOST:$PORT encryption=$ENCRYPTION"
WORK="$BACKUP_DIR/$BACKUP_ID.sql"
t0=$(date +%s)

mysqldump --single-transaction --quick --source-data=2 --flush-logs --set-gtid-purged=OFF \
  --routines --triggers --hex-blob --default-character-set=utf8mb4 \
  --host "$HOST" --port "$PORT" --user "$USER" --result-file "$WORK" "$DATABASE" \
  || on_error "mysqldump failed"
t1=$(date +%s); DUMP_SECONDS=$((t1 - t0))

BINLOG_FILE=$(sed -n "s/.*MASTER_LOG_FILE='\([^']*\)'.*/\1/p" "$WORK" | head -n1 || true)
BINLOG_POS=$(sed -n "s/.*MASTER_LOG_POS=\([0-9]*\).*/\1/p" "$WORK" | head -n1 || true)
if [ -z "$BINLOG_FILE" ]; then BINLOG_FILE=$(sed -n "s/.*SOURCE_LOG_FILE='\([^']*\)'.*/\1/p" "$WORK" | head -n1 || true); fi
if [ -z "$BINLOG_POS" ]; then BINLOG_POS=$(sed -n "s/.*SOURCE_LOG_POS=\([0-9]*\).*/\1/p" "$WORK" | head -n1 || true); fi
[ -n "$BINLOG_FILE" ] || on_error "could not parse binlog coordinates (binlog disabled?)"
log "binlog position $BINLOG_FILE:$BINLOG_POS (dump took ${DUMP_SECONDS}s)"

gzip -f "$WORK"
ARTIFACT="$WORK.gz"

case "$ENCRYPTION" in
  gpg)
    [ -n "$GPG_RECIPIENT" ] || on_error "encryption=gpg requires --gpg-recipient"
    gpg --batch --yes --trust-model always --encrypt --recipient "$GPG_RECIPIENT" --output "$ARTIFACT.gpg" "$ARTIFACT" || on_error "gpg failed"
    rm -f "$ARTIFACT"; ARTIFACT="$ARTIFACT.gpg";;
  openssl-aes-256-cbc)
    [ -n "$OPENSSL_KEY_FILE" ] || on_error "encryption=openssl requires --openssl-key-file or BACKUP_OPENSSL_PASS_FILE"
    openssl enc -aes-256-cbc -salt -pbkdf2 -in "$ARTIFACT" -out "$ARTIFACT.enc" -pass "file:$OPENSSL_KEY_FILE" || on_error "openssl failed"
    rm -f "$ARTIFACT"; ARTIFACT="$ARTIFACT.enc";;
  none) : ;;
  *) on_error "unknown encryption: $ENCRYPTION";;
esac

"$PYTHON" "$SCRIPT_DIR/verify_backup.py" build --dump "$ARTIFACT" --database "$DATABASE" \
  --backup-mode full+binlog --binlog-file "$BINLOG_FILE" --binlog-pos "$BINLOG_POS" \
  --encryption "$ENCRYPTION" --mysqldump-version "$(mysqldump --version)" \
  --offsite-target "$OFFSITE" --out "$MANIFEST" || on_error "manifest build failed"

if [ "$NO_VERIFY" -eq 0 ]; then
  V_ARGS=(verify --manifest "$MANIFEST")
  [ "$ENCRYPTION" != none ] && V_ARGS+=(--require-encryption)
  "$PYTHON" "$SCRIPT_DIR/verify_backup.py" "${V_ARGS[@]}" || on_error "backup verification FAILED"
fi

if [ -n "$OFFSITE" ]; then
  mkdir -p "$OFFSITE"
  cp -f "$ARTIFACT" "$MANIFEST" "$OFFSITE"/
  log "offsite copy -> $OFFSITE"
fi

PLAN=$("$PYTHON" "$SCRIPT_DIR/verify_backup.py" plan-retention --backup-dir "$BACKUP_DIR" \
  --daily "$DAILY" --weekly "$WEEKLY" --monthly "$MONTHLY" --json || true)
echo "$PLAN" | grep -o '"delete":[^]]*]' | grep -o '"[^"]*"' | grep -v '"delete"' | tr -d '"' | while read -r del; do
  [ -n "$del" ] || continue
  rm -f "$BACKUP_DIR/$del"* 2>/dev/null || true
  log "retention: removed $del"
done

SIZE=$(wc -c < "$ARTIFACT" | tr -d ' ')
log "RESULT: SUCCESS artifact=$ARTIFACT bytes=$SIZE manifest=$MANIFEST"
