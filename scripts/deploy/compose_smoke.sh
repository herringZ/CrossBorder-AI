#!/usr/bin/env bash
# P2.11-06 Docker Compose 部署校验（Linux/CI 变体）
# 1) 静态校验；2) 有 docker -> config/build/up/ps/端点/logs/down；3) 无 docker -> NOT VERIFIED。
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
COMPOSE_FILES=(-f docker-compose.yml)
if [[ "${PROD:-0}" == "1" ]]; then COMPOSE_FILES+=(-f scripts/deploy/docker-compose.prod.yml); fi
ENV_ARGS=()
if [[ -n "${ENV_FILE:-}" ]]; then ENV_ARGS=(--env-file "$ENV_FILE"); fi

echo "[compose] == static validate =="
python scripts/infra/probes/validate_compose.py || { echo "[compose][FAIL] static validation"; exit 1; }

if ! command -v docker >/dev/null 2>&1; then
  echo "[compose] NOT VERIFIED: 本机无 docker CLI；仅完成静态校验。"
  echo "[compose] 未执行: compose config/build/up/ps/logs/down、健康、业务/AI/报告/MCP 真实链路。"
  exit 0
fi

dc() { docker compose "${ENV_ARGS[@]}" "${COMPOSE_FILES[@]}" "$@"; }
echo "[compose] == config =="; dc config -q || { echo "[compose][FAIL] config"; exit 1; }
echo "[compose] == build ==";  dc build   || { echo "[compose][FAIL] build";  exit 1; }
echo "[compose] == up ==";     dc up -d   || { echo "[compose][FAIL] up";     exit 1; }
echo "[compose] == ps ==";     dc ps

# 等待 healthy（最多 180s）
for i in $(seq 1 36); do
  unhealthy=$(dc ps --format '{{.Service}} {{.State}} {{if .Health}}{{.Health}}{{end}}' | grep -vE 'running (healthy)?$' | grep -v 'migrate' | wc -l)
  if [[ "$unhealthy" -eq 0 ]]; then echo "[compose] all healthy"; break; fi
  sleep 5
done

BASE="http://127.0.0.1:8080"
for path in /healthz /health/live /health /openapi.json; do
  code=$(curl -s -o /dev/null -w '%{http_code}' "$BASE$path" || echo ERR)
  echo "[compose] GET $path -> $code"
done

echo "[compose] == logs =="; dc logs --tail 80 --no-color
if [[ "${KEEP_UP:-0}" != "1" ]]; then echo "[compose] == down -v =="; dc down -v; fi
echo "[compose] DONE"
