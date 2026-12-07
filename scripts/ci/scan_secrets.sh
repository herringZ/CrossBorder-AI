#!/usr/bin/env bash
# P2.8-05 CI：扫描仓库是否误提交真实密钥/凭据（高信噪模式，避免误报）。
# 命中即 exit 1。排除第三方依赖/构建产物/虚拟环境。
set -u

echo "[scan_secrets] scanning tracked-style source tree (excluding vendored/build dirs)..."

# 高信噪模式：私钥头、AWS AK、常见支付/Platform Live key、真实 Fernet key 结构等。
PATTERNS='-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----|AKIA[0-9A-Z]{16}|sk_live_[0-9a-zA-Z]{10,}|xox[baprs]-[0-9A-Za-z-]{10,}'

found=0
# grep 递归；排除 node_modules /.venv / dist / __pycache__ / .git / 二进制
hits=$(grep -rInE "$PATTERNS" . \
  --exclude-dir=.git \
  --exclude-dir=node_modules \
  --exclude-dir=.venv \
  --exclude-dir=.venv312 \
  --exclude-dir=dist \
  --exclude-dir=__pycache__ \
  --exclude-dir=.cb-infra-verify \
  --exclude='*.pyc' 2>/dev/null || true)

if [ -n "$hits" ]; then
  echo "[scan_secrets] potential secrets found:"
  echo "$hits"
  found=1
fi

# 断言 .env 未被跟踪（不应出现在仓库中；只应有 .env.example）
if [ -f ".env" ]; then
  if command -v git >/dev/null 2>&1 && git ls-files --error-unmatch .env >/dev/null 2>&1; then
    echo "[scan_secrets] .env is tracked by git (must NOT be committed)"
    found=1
  fi
fi

if [ "$found" -ne 0 ]; then
  echo "[scan_secrets] FAIL: potential committed secret(s) detected" >&2
  exit 1
fi

echo "[scan_secrets] OK: no high-signal secrets detected; .env not tracked"
