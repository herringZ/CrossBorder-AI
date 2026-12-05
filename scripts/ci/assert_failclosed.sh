#!/usr/bin/env bash
# CI: 断言生产环境缺失必需密钥时，后端进程启动即 fail-closed（非零退出/报错）。
set -u

log="$(mktemp)"

set +e
env \
  -u CREDENTIAL_ENCRYPTION_KEY \
  -u LICENSE_CODE_PEPPER \
  -u AUTH_JWT_SECRET \
  APP_ENV=production \
  SECURITY_CONFIG_STRICT=true \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8099 >"${log}" 2>&1
code=$?
set -e

echo "[assert_failclosed] exit_code=${code}"
tail -n 50 "${log}" || true

if grep -qE "SecurityConfigError|缺少必需安全密钥|CREDENTIAL_ENCRYPTION_KEY" "${log}"; then
  echo "[assert_failclosed] OK: startup refused (fail-closed)"
  exit 0
fi

echo "[assert_failclosed] FAIL: expected fail-closed startup error not found" >&2
exit 1
