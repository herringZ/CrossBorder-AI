#!/usr/bin/env bash
# TASK-08 restore a verified MySQL logical backup into an INDEPENDENT, non-production
# target. Destructive to the TARGET database only. Linux counterpart of restore_mysql.ps1.
#
# Guards (fail-closed): --confirm-non-prod required; APP_ENV=production refused;
# target name containing 'prod' refused (unless --allow-prod-name); target == source
# refused (unless --allow-same-database); manifest verified before restore.
#
# Usage:
#   ./restore_mysql.sh --manifest /var/backups/mysql/x.manifest.json \
#       --target-host 127.0.0.1 --target-port 3306 --target-user root --confirm-non-prod
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

MANIFEST=""; THOST=127.0.0.1; TPORT=3306; TUSER=root; TDB=""
ALLOW_SAME=0; ALLOW_PROD=0; CONFIRM=0; SKIP_VERIFY=0
OPENSSL_KEY_FILE="${BACKUP_OPENSSL_PASS_FILE:-}"
PYTHON="${CB_PYTHON:-$(command -v python3 || command -v python || true)}"
[ -z "${MYSQL_PWD:-}" ] && MYSQL_PWD=""

while [ $# -gt 0 ]; do
  case "$1" in
    --manifest) MANIFEST="$2"; shift 2;;
    --target-host) THOST="$2"; shift 2;;
    --target-port) TPORT="$2"; shift 2;;
    --target-user) TUSER="$2"; shift 2;;
    --target-password) MYSQL_PWD="$2"; shift 2;;
    --target-database) TDB="$2"; shift 2;;
    --openssl-key-file) OPENSSL_KEY_FILE="$2"; shift 2;;
    --allow-same-database) ALLOW_SAME=1; shift;;
    --allow-prod-name) ALLOW_PROD=1; shift;;
    --confirm-non-prod) CONFIRM=1; shift;;
    --skip-verify) SKIP_VERIFY=1; shift;;
    *) echo "[restore] unknown arg: $1" >&2; exit 2;;
  esac
done
log() { echo "[restore] $*"; }
[ -n "$MANIFEST" ] || { echo "[restore] --manifest required" >&2; exit 2; }
[ "$CONFIRM" -eq 1 ] || { echo "[restore] REFUSED: --confirm-non-prod required" >&2; exit 2; }
[ "${APP_ENV:-}" = production ] && { echo "[restore] REFUSED: APP_ENV=production" >&2; exit 2; }

SRC_DB=$("$PYTHON" -c "import json,sys;print(json.load(open(sys.argv[1]))['database'])" "$MANIFEST")
[ -n "$TDB" ] || TDB="${SRC_DB}_restored"
[ "$ALLOW_PROD" -eq 0 ] && echo "$TDB" | grep -qi prod && { echo "[restore] REFUSED: target '$TDB' looks like prod" >&2; exit 2; }
[ "$ALLOW_SAME" -eq 0 ] && [ "$TDB" = "$SRC_DB" ] && { echo "[restore] REFUSED: target == source '$SRC_DB'" >&2; exit 2; }
log "target=$THOST:$TPORT db=$TDB source_db=$SRC_DB"

if [ "$SKIP_VERIFY" -eq 0 ]; then
  "$PYTHON" "$SCRIPT_DIR/verify_backup.py" verify --manifest "$MANIFEST" || { echo "[restore] manifest verification FAILED" >&2; exit 1; }
fi

ART_DIR=$(cd "$(dirname "$MANIFEST")" && pwd)
ART_NAME=$("$PYTHON" -c "import json,sys;print(json.load(open(sys.argv[1]))['files'][0]['path'])" "$MANIFEST")
ART="$ART_DIR/$ART_NAME"
ALG=$("$PYTHON" -c "import json,sys;print(json.load(open(sys.argv[1]))['files'][0]['encryption']['alg'])" "$MANIFEST")
COMP=$("$PYTHON" -c "import json,sys;print(json.load(open(sys.argv[1]))['files'][0]['compression'])" "$MANIFEST")
[ -f "$ART" ] || { echo "[restore] artifact missing: $ART" >&2; exit 1; }

TMP=$(mktemp); GZ="$ART"
case "$ALG" in
  gpg) gpg --batch --yes --decrypt --output "$TMP.gz" "$ART" || exit 1; GZ="$TMP.gz";;
  openssl-aes-256-cbc) [ -n "$OPENSSL_KEY_FILE" ] || { echo "need openssl key file" >&2; exit 1; }
      openssl enc -d -aes-256-cbc -pbkdf2 -in "$ART" -out "$TMP.gz" -pass "file:$OPENSSL_KEY_FILE" || exit 1; GZ="$TMP.gz";;
  *) : ;;
esac
if [ "$COMP" = gzip ]; then gunzip -c "$GZ" > "$TMP"; else cp "$GZ" "$TMP"; fi

export MYSQL_PWD
mysql --host "$THOST" --port "$TPORT" --user "$TUSER" --protocol TCP \
  -e "CREATE DATABASE IF NOT EXISTS \`$TDB\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;" || { echo "[restore] create db failed" >&2; exit 1; }
mysql --host "$THOST" --port "$TPORT" --user "$TUSER" --protocol TCP --default-character-set=utf8mb4 "$TDB" < "$TMP" || { echo "[restore] load failed" >&2; exit 1; }
rm -f "$TMP" "$TMP.gz"
VER=$(mysql --host "$THOST" --port "$TPORT" --user "$TUSER" --protocol TCP -N -B -e "SELECT version_num FROM alembic_version;" "$TDB")
log "restored alembic_version=$VER"
log "RESULT: SUCCESS"
