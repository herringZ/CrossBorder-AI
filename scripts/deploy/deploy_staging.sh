#!/usr/bin/env bash
# =============================================================================
# P2.12.1-04/05 —— Staging 部署编排（应用层，非 schema 回滚）
# -----------------------------------------------------------------------------
# 面向 Linux staging 主机。流程：预检 -> 静态配置校验 -> （可选）生产前备份
#   -> 记录回滚状态 -> compose config/build/up -d -> 等待 healthy -> 健康门禁
#   -> 失败自动调用 rollback_staging.sh（应用回滚，绝不默认 downgrade）。
#
# 诚实原则：**无 Docker CLI 时只做静态校验并明确打印 NOT VERIFIED，不伪造真实运行**；
#           容器 config/build/up/ps/logs/健康/迁移/卷持久化等需具备 Docker 的主机执行。
# 只读后端/业务：本脚本仅部署编排，不开放任何平台写操作；不进入 Phase 3。
#
# 必需环境变量：
#   STAGING_ENV_FILE   指向 staging 的密钥 env 文件（不入库；参考 scripts/deploy/env.production.example）
# 可选：
#   IMAGE_TAG          本次发布镜像 tag（默认由 compose 的 IMAGE_TAG:-p211 决定）
#   STAGING_BASE_URL   健康门禁基址（默认 http://127.0.0.1:8080）
#   HEALTH_TIMEOUT_SEC 等待 healthy 秒数（默认 300）
#   BACKUP_ENABLE=1    部署前执行 scripts/db/backup_mysql.sh（生产前必须有效备份）
#   REQUIRE_DOCKER=1   无 docker 由“NOT VERIFIED 退出0”改为“失败退出非0”（CI 用）
#   DEPLOY_STATE_FILE  回滚状态文件（默认 /var/lib/crossborder/staging_deploy_state.json）
#   PYTHON             python 解释器（默认 python3）
#
# 用法：STAGING_ENV_FILE=/secure/staging.env REQUIRE_DOCKER=1 bash scripts/deploy/deploy_staging.sh
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT"

COMPOSE_FILES=(-f docker-compose.yml -f scripts/deploy/docker-compose.prod.yml)
ENV_FILE="${STAGING_ENV_FILE:-}"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT_SEC:-300}"
BASE_URL="${STAGING_BASE_URL:-http://127.0.0.1:8080}"
REQUIRE_DOCKER="${REQUIRE_DOCKER:-0}"
DEPLOY_STATE_FILE="${DEPLOY_STATE_FILE:-/var/lib/crossborder/staging_deploy_state.json}"
BACKUP_ENABLE="${BACKUP_ENABLE:-0}"
PY="${PYTHON:-python3}"

log() { echo "[deploy_staging] $*"; }
fail() { echo "[deploy_staging][FAIL] $*" >&2; exit 1; }

# ---- 1) 预检：env 文件、必需键、非占位、APP_ENV=production ----
[ -n "$ENV_FILE" ] || fail "必须设置 STAGING_ENV_FILE（staging 密钥文件，不入库）"
[ -f "$ENV_FILE" ] || fail "env 文件不存在: $ENV_FILE"
for k in MYSQL_ROOT_PASSWORD MYSQL_PASSWORD CREDENTIAL_ENCRYPTION_KEY LICENSE_CODE_PEPPER \
         AUTH_JWT_SECRET PAIRING_CODE_PEPPER DEVICE_CREDENTIAL_PEPPER; do
  grep -qE "^${k}=.+" "$ENV_FILE" || fail "env 缺少或为空: $k"
done
grep -qE '^APP_ENV=(production|prod)[[:space:]]*$' "$ENV_FILE" || fail "APP_ENV 必须为 production"
if grep -qiE '=(change-me|changeme|placeholder|example|your-|<replace)' "$ENV_FILE"; then
  fail "env 含占位/弱值（生产禁占位密钥/弱口令）"
fi
log "preflight env OK（必需密钥齐全、非占位、APP_ENV=production）"

# ---- 2) 静态配置校验（无需 Docker，真实可复跑）----
log "== 静态校验 validate_compose.py =="
"$PY" scripts/infra/probes/validate_compose.py || fail "validate_compose 静态校验失败"
log "== 静态校验 verify_staging_config.py =="
"$PY" scripts/deploy/verify_staging_config.py || fail "verify_staging_config 静态校验失败"

# ---- 3) Docker 可用性（无 docker -> 诚实 NOT VERIFIED）----
if ! command -v docker >/dev/null 2>&1; then
  log "NOT VERIFIED: 本机无 docker CLI，仅完成静态配置校验。"
  log "未执行: compose config/build/up -d/ps/logs/down、健康、迁移、卷持久化、重启存活。"
  log "真实容器运行 = NOT VERIFIED（需在具备 Docker 的 staging 主机重跑本脚本）。"
  if [ "$REQUIRE_DOCKER" = "1" ]; then fail "REQUIRE_DOCKER=1 但无 docker CLI"; fi
  exit 0
fi
dc() { docker compose --env-file "$ENV_FILE" "${COMPOSE_FILES[@]}" "$@"; }
log "docker: $(docker --version 2>&1)"

# ---- 4) 生产前备份（可选但生产强烈建议）----
if [ "$BACKUP_ENABLE" = "1" ]; then
  [ -f scripts/db/backup_mysql.sh ] || fail "BACKUP_ENABLE=1 但缺 scripts/db/backup_mysql.sh"
  log "== pre-deploy backup（gpg/openssl 加密 + 可选异地，由 env 控制）=="
  bash scripts/db/backup_mysql.sh || fail "pre-deploy backup 失败（生产前必须有有效备份，拒绝继续）"
fi

# ---- 5) 记录回滚状态（当前镜像 tag / git / 时间；不含密钥）----
if [ -n "${PY}" ] && command -v "$PY" >/dev/null 2>&1; then
  mkdir -p "$(dirname "$DEPLOY_STATE_FILE")" 2>/dev/null || true
  "$PY" - "$DEPLOY_STATE_FILE" "$ENV_FILE" <<'PYEOF' || log "WARN: 回滚状态记录失败（不阻断部署）"
import json, sys, subprocess, datetime
state_path, envfile = sys.argv[1], sys.argv[2]
def sh(cmd):
    try:
        return subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return ""
services = {}
raw = sh(["docker", "compose", "--env-file", envfile, "-f", "docker-compose.yml",
          "-f", "scripts/deploy/docker-compose.prod.yml", "ps", "--format", "json"])
for line in raw.splitlines():
    line = line.strip()
    if not line:
        continue
    try:
        obj = json.loads(line)
    except Exception:
        # 新版 compose 可能整段返回 JSON 数组
        try:
            for o in json.loads(raw):
                services[o.get("Service", "?")] = o.get("Image", "")
        except Exception:
            pass
        break
    services[obj.get("Service", "?")] = obj.get("Image", "")
state = {"timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
         "git_head": sh(["git", "rev-parse", "HEAD"]), "services": services}
with open(state_path, "w", encoding="utf-8") as f:
    json.dump(state, f, ensure_ascii=False, indent=2)
print(f"[deploy_staging] rollback state -> {state_path}")
PYEOF
fi

# ---- 6) 部署 ----
log "== docker compose config -q =="; dc config -q || fail "compose config 失败（缺必需密钥/语法错误）"
log "== docker compose build ==";     dc build   || fail "compose build 失败"
log "== docker compose up -d ==";     dc up -d --remove-orphans || fail "compose up 失败"

# ---- 7) 等待 healthy（migrate 一次性任务不计）----
log "== wait healthy (<= ${HEALTH_TIMEOUT}s) =="
deadline=$(( $(date +%s) + HEALTH_TIMEOUT ))
while :; do
  bad=$(dc ps --format '{{.Service}} {{.State}} {{if .Health}}{{.Health}}{{end}}' 2>/dev/null \
        | awk '$1!="migrate" && ($2!="running" || ($3!="" && $3!="healthy"))' | wc -l | tr -d ' ' || true)
  bad="${bad:-0}"
  dc ps || true
  if [ "$bad" -eq 0 ]; then log "all healthy"; break; fi
  if [ "$(date +%s)" -ge "$deadline" ]; then log "WARN: 超时未全部 healthy，继续采 logs 供诊断"; break; fi
  sleep 5
done

# ---- 8) 健康门禁：/health/ready 必须 200（DB+Redis 关键依赖）----
log "== health gate: $BASE_URL/health/ready =="
code=$(curl -s -o /dev/null -w '%{http_code}' "$BASE_URL/health/ready" || echo ERR)
log "GET /health/ready -> $code"
if [ "$code" != "200" ]; then
  log "health gate FAILED -> 触发应用回滚（不回退 schema）"
  STAGING_ENV_FILE="$ENV_FILE" DEPLOY_STATE_FILE="$DEPLOY_STATE_FILE" bash scripts/deploy/rollback_staging.sh || true
  fail "部署后健康门禁失败（已尝试应用回滚）"
fi

# ---- 9) 采集运行态证据（logs 快照）----
log "== docker compose ps =="; dc ps || true
log "== docker compose logs --tail 120 =="; dc logs --tail 120 --no-color || true
log "DEPLOY OK — staging 部署完成（真实证据以本次 ps/logs/health 输出为准）"
