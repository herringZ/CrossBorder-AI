#!/usr/bin/env bash
# =============================================================================
# P2.12.1-04/05 —— Staging 回滚（应用优先；禁止把 alembic downgrade 当默认回滚）
# -----------------------------------------------------------------------------
# 回滚优先级（与 docs/P2.11_RELEASE_ROLLBACK.md 一致）：
#   1) 应用回滚（首选）：镜像 tag 回退到上一版本 -> compose up -d，不动 schema。
#   2) 前向修复：发现 bug 用新迁移修复。
#   3) 备份 + PITR：数据被误改/需回历史点 -> 全量备份 + binlog 定点恢复（破坏性，需 CONFIRM=1）。
#   4) alembic downgrade：**默认禁止**（多数迁移 downgrade 会 drop_table/drop_column 丢数据）。
#
# 诚实原则：无 Docker -> NOT VERIFIED（不伪造回滚成功）。破坏性恢复需显式 CONFIRM=1。
# 只读后端/业务：回滚仅切换镜像/恢复数据，不开放平台写操作。
#
# 环境变量：
#   STAGING_ENV_FILE         staging 密钥 env（必需，docker 可用时）
#   ROLLBACK_IMAGE_TAG       要回退到的镜像 tag（应用回滚目标）
#   DEPLOY_STATE_FILE        上次部署状态（默认 /var/lib/crossborder/staging_deploy_state.json）
#   RESTORE_BACKUP_MANIFEST  若提供：从该备份清单恢复（破坏性，需 CONFIRM=1）
#   CONFIRM=1                确认执行破坏性恢复
#   STAGING_BASE_URL         回滚后健康校验基址（默认 http://127.0.0.1:8080）
#
# 用法：
#   ROLLBACK_IMAGE_TAG=p211-old STAGING_ENV_FILE=/secure/staging.env bash scripts/deploy/rollback_staging.sh
#   CONFIRM=1 RESTORE_BACKUP_MANIFEST=/var/backups/mysql/x.manifest.json \
#     STAGING_ENV_FILE=/secure/staging.env bash scripts/deploy/rollback_staging.sh
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT"

COMPOSE_FILES=(-f docker-compose.yml -f scripts/deploy/docker-compose.prod.yml)
ENV_FILE="${STAGING_ENV_FILE:-}"
DEPLOY_STATE_FILE="${DEPLOY_STATE_FILE:-/var/lib/crossborder/staging_deploy_state.json}"
TARGET_IMAGE_TAG="${ROLLBACK_IMAGE_TAG:-}"
RESTORE_BACKUP_MANIFEST="${RESTORE_BACKUP_MANIFEST:-}"
CONFIRM="${CONFIRM:-0}"
BASE_URL="${STAGING_BASE_URL:-http://127.0.0.1:8080}"

log() { echo "[rollback_staging] $*"; }
fail() { echo "[rollback_staging][FAIL] $*" >&2; exit 1; }

log "策略：应用回滚（镜像 tag）+ 备份/PITR；**不执行 alembic downgrade**（多数迁移不可逆，会丢数据）。"

if ! command -v docker >/dev/null 2>&1; then
  log "NOT VERIFIED: 本机无 docker CLI，无法执行应用回滚/健康校验。本机未真实回滚。"
  log "需在具备 Docker 的 staging 主机重跑本脚本。"
  exit 0
fi
[ -n "$ENV_FILE" ] || fail "docker 可用时必须设置 STAGING_ENV_FILE"
[ -f "$ENV_FILE" ] || fail "env 文件不存在: $ENV_FILE"

# ---- 选项 A：应用回滚（镜像 tag 回退）----
if [ -n "$TARGET_IMAGE_TAG" ]; then
  log "应用回滚到 IMAGE_TAG=$TARGET_IMAGE_TAG（不改 schema）"
  IMAGE_TAG="$TARGET_IMAGE_TAG" docker compose --env-file "$ENV_FILE" "${COMPOSE_FILES[@]}" \
    up -d --remove-orphans || fail "应用回滚 up 失败"
  sleep 5
  code=$(curl -s -o /dev/null -w '%{http_code}' "$BASE_URL/health/ready" || echo ERR)
  log "回滚后 GET /health/ready -> $code"
  if [ "$code" != "200" ]; then
    log "WARN: 回滚后就绪探针非 200；请检查 logs 与依赖（DB/Redis）。"
  else
    log "应用回滚后健康通过。"
  fi
  docker compose --env-file "$ENV_FILE" "${COMPOSE_FILES[@]}" ps || true
  exit 0
fi

# ---- 无显式 target：读取上次部署状态给出提示（不擅自回滚）----
if [ -f "$DEPLOY_STATE_FILE" ]; then
  log "读取上次部署状态（仅提示，不含明文密钥）："
  cat "$DEPLOY_STATE_FILE" || true
  log "如需回滚，请用 ROLLBACK_IMAGE_TAG=<上一版本tag> 重新运行以执行镜像回滚。"
else
  log "NOT VERIFIED: 未提供 ROLLBACK_IMAGE_TAG 且无部署状态文件 $DEPLOY_STATE_FILE，无法确定回滚目标。"
fi

# ---- 选项 B：从备份恢复（破坏性，需 CONFIRM=1）----
if [ -n "$RESTORE_BACKUP_MANIFEST" ]; then
  [ "$CONFIRM" = "1" ] || fail "从备份恢复为破坏性操作，需 CONFIRM=1"
  [ -f scripts/db/restore_mysql.sh ] || fail "缺 scripts/db/restore_mysql.sh"
  log "== 从备份恢复（破坏性；需真实 DB 连接 env；请双人复核）=="
  bash scripts/db/restore_mysql.sh --manifest "$RESTORE_BACKUP_MANIFEST" || fail "备份恢复失败"
  log "备份恢复完成；请重新验证 schema 版本与关键表（见 docs/P2.11_RELEASE_ROLLBACK.md §7）。"
  exit 0
fi

log "未执行任何回滚动作（无 ROLLBACK_IMAGE_TAG / RESTORE_BACKUP_MANIFEST）。"
