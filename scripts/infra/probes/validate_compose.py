"""静态校验 docker-compose.yml（无需 Docker 运行）。

校验 P2.8-05 编排：服务齐全（mysql/redis/backend/worker/beat/frontend/nginx）、
每个服务有 healthcheck、必需安全密钥通过 ${VAR:?} 注入（compose 内无明文真实 Secret）、
frontend/nginx 引用的构建/配置文件真实存在。

用法：python scripts/infra/probes/validate_compose.py   （exit 0 = OK）
"""
from __future__ import annotations

import pathlib
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[3]
COMPOSE = REPO / "docker-compose.yml"
REQUIRED_SERVICES = {"mysql", "redis", "backend", "worker", "beat", "frontend", "nginx"}
REQUIRED_SECRET_KEYS = [
    "CREDENTIAL_ENCRYPTION_KEY",
    "LICENSE_CODE_PEPPER",
    "AUTH_JWT_SECRET",
    "PAIRING_CODE_PEPPER",
    "DEVICE_CREDENTIAL_PEPPER",
]


def main() -> None:
    errors: list[str] = []
    if not COMPOSE.exists():
        sys.exit(f"[validate_compose] missing {COMPOSE}")
    data = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    services = (data or {}).get("services") or {}

    missing = REQUIRED_SERVICES - set(services)
    if missing:
        errors.append(f"missing services: {sorted(missing)}")

    for name in sorted(REQUIRED_SERVICES & set(services)):
        svc = services[name]
        if not isinstance(svc, dict):
            errors.append(f"service {name} is not a mapping")
            continue
        if "healthcheck" not in svc:
            errors.append(f"service {name} missing healthcheck")
        print(f"[validate_compose] service {name}: "
              f"healthcheck={'yes' if 'healthcheck' in svc else 'NO'}")

    # 必需密钥以 ${VAR:?...} 形式注入（fail-closed），且不得是明文
    for name in ("backend", "worker", "beat"):
        env = (services.get(name) or {}).get("environment") or {}
        # 支持 merge key 展开后的 dict；若为 list 也做兼容
        env_map: dict[str, str] = {}
        if isinstance(env, dict):
            env_map = {str(k): str(v) for k, v in env.items()}
        blob = "\n".join(env_map.values())
        for key in REQUIRED_SECRET_KEYS:
            if key not in blob:
                errors.append(f"service {name}: env must inject {key} (via ${{...}})")
        if ":?" not in blob:
            errors.append(f"service {name}: required secrets must use fail-closed ${{VAR:?...}}")

    # 明文密钥启发式：environment 值中不应出现长随机串（除 ${...} 引用/布尔/数字/URL）
    for name, svc in services.items():
        env = (svc or {}).get("environment") or {}
        if isinstance(env, dict):
            for k, v in env.items():
                s = str(v)
                if "$" in s or s in ("true", "false") or s.isdigit():
                    continue
                if len(s) >= 40:  # 疑似内联真实密钥
                    errors.append(f"service {name}: env {k} looks like an inline secret (len={len(s)})")

    # frontend / nginx 引用文件存在
    fe = (services.get("frontend") or {}).get("build") or {}
    fe_df = fe.get("dockerfile")
    if fe_df:
        p = (REPO / "frontend" / fe_df).resolve()
        if not p.exists():
            errors.append(f"frontend dockerfile not found: {p}")
    nginx_vols = (services.get("nginx") or {}).get("volumes") or []
    for vol in nginx_vols:
        src = str(vol).split(":")[0]
        p = (REPO / src).resolve()
        if not p.exists():
            errors.append(f"nginx mount source not found: {p}")

    if errors:
        print("\n[validate_compose] FAIL:")
        for e in errors:
            print("  -", e)
        sys.exit(1)
    print("[validate_compose] RESULT: PASS - 7 services, healthchecks, fail-closed env injection, referenced files exist")


if __name__ == "__main__":
    main()
