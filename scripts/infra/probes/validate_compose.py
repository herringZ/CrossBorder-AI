"""静态校验 docker-compose.yml（无需 Docker 运行）。

P2.11-06 校验项（对应 TASK-06 验收）：
- 服务齐全：mysql/redis/backend/worker/beat/frontend/nginx + 一次性 migrate；
- 每个长期服务有 healthcheck 与 restart: unless-stopped；migrate 为 restart: "no"；
- 必需安全密钥通过 ${VAR:?...} 注入（编排层 fail-closed，compose 内无明文真实 Secret）；
- 私网：定义 cb_edge / cb_data(internal)；mysql/redis 仅接入 cb_data；
- 持久化命名卷 mysql_data / redis_data 并从服务引用；
- DB/Redis 健康依赖（depends_on service_healthy）；backend/worker/beat 依赖 migrate 完成；
- 资源限制 deploy.resources.limits（cpus + memory）；
- 构建：backend/frontend/nginx 的 Dockerfile 与 nginx 配置真实存在；
- 基础镜像固定（无 :latest）。

用法：python scripts/infra/probes/validate_compose.py   （exit 0 = OK）
"""
from __future__ import annotations

import pathlib
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[3]
COMPOSE = REPO / "docker-compose.yml"

# 7 个业务服务；migrate 为一次性任务（不计入长期服务，但必须存在）
BUSINESS_SERVICES = ["mysql", "redis", "backend", "worker", "beat", "frontend", "nginx"]
LONG_RUNNING = set(BUSINESS_SERVICES)
REQUIRED_SECRET_KEYS = [
    "CREDENTIAL_ENCRYPTION_KEY",
    "LICENSE_CODE_PEPPER",
    "AUTH_JWT_SECRET",
    "PAIRING_CODE_PEPPER",
    "DEVICE_CREDENTIAL_PEPPER",
]
# 基础镜像不得使用 :latest
PINNED_IMAGES = {
    "mysql": "mysql:",
    "redis": "redis:",
}


def _env_map(svc: dict) -> dict[str, str]:
    env = svc.get("environment") or {}
    if isinstance(env, dict):
        return {str(k): str(v) for k, v in env.items()}
    out: dict[str, str] = {}
    if isinstance(env, list):
        for item in env:
            k, _, v = str(item).partition("=")
            out[k] = v
    return out


def _image_tag_ok(image: str) -> bool:
    # 形如 name:tag（tag 非空且非 latest）
    if "@sha256:" in image:
        return True
    if ":" not in image.rsplit("/", 1)[-1]:
        return False
    tag = image.rsplit(":", 1)[-1]
    return bool(tag) and tag.lower() != "latest"


def main() -> None:
    errors: list[str] = []
    if not COMPOSE.exists():
        sys.exit(f"[validate_compose] missing {COMPOSE}")
    data = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    services = (data or {}).get("services") or {}
    networks = (data or {}).get("networks") or {}
    volumes = (data or {}).get("volumes") or {}

    # 1) 服务齐全
    required = set(BUSINESS_SERVICES) | {"migrate"}
    missing = required - set(services)
    if missing:
        errors.append(f"missing services: {sorted(missing)}")

    # 2) healthcheck / restart
    for name in BUSINESS_SERVICES:
        svc = services.get(name) or {}
        if "healthcheck" not in svc:
            errors.append(f"service {name} missing healthcheck")
        if (svc.get("restart") or "").strip() != "unless-stopped":
            errors.append(f"service {name} restart must be 'unless-stopped' (got {svc.get('restart')!r})")
    migrate = services.get("migrate") or {}
    if str(migrate.get("restart")).strip().strip('"') != "no":
        errors.append(f"migrate restart must be 'no' (got {migrate.get('restart')!r})")

    # 3) 必需密钥 fail-closed 注入（backend/worker/beat/migrate）
    for name in ("backend", "worker", "beat", "migrate"):
        env = _env_map(services.get(name) or {})
        blob = "\n".join(env.values())
        for key in REQUIRED_SECRET_KEYS:
            if key not in env:
                errors.append(f"service {name}: env must inject {key}")
            elif ":?" not in str(env.get(key, "")):
                errors.append(f"service {name}: {key} must use fail-closed ${{VAR:?...}}")
        if "$" not in blob:
            errors.append(f"service {name}: environment looks static/inline (no ${{...}} refs)")

    # 4) 私网 / 网络
    if "cb_data" not in networks:
        errors.append("network cb_data missing")
    elif not (networks.get("cb_data") or {}).get("internal"):
        errors.append("network cb_data must be internal: true (私网)")
    if "cb_edge" not in networks:
        errors.append("network cb_edge missing")
    for name in ("mysql", "redis"):
        nets = (services.get(name) or {}).get("networks") or []
        if "cb_edge" in nets:
            errors.append(f"service {name} must NOT join cb_edge (私网隔离)")
        if "cb_data" not in nets:
            errors.append(f"service {name} must join cb_data")
    for name in ("backend", "worker", "beat", "migrate"):
        nets = (services.get(name) or {}).get("networks") or []
        if "cb_data" not in nets:
            errors.append(f"service {name} must join cb_data")

    # 5) 持久化卷
    for vol in ("mysql_data", "redis_data"):
        if vol not in volumes:
            errors.append(f"named volume {vol} not declared")
    mysql_vols = (services.get("mysql") or {}).get("volumes") or []
    redis_vols = (services.get("redis") or {}).get("volumes") or []
    if not any("mysql_data" in str(v) for v in mysql_vols):
        errors.append("mysql must mount mysql_data")
    if not any("redis_data" in str(v) for v in redis_vols):
        errors.append("redis must mount redis_data")

    # 6) 健康依赖 + 迁移完成依赖
    def _dep_condition(svc_name: str, dep: str) -> str | None:
        dep_on = (services.get(svc_name) or {}).get("depends_on") or {}
        if isinstance(dep_on, dict):
            return (dep_on.get(dep) or {}).get("condition")
        return None

    for name in ("backend", "worker", "beat", "migrate"):
        if _dep_condition(name, "mysql") != "service_healthy":
            errors.append(f"service {name}: depends_on mysql must be service_healthy")
        if _dep_condition(name, "redis") != "service_healthy":
            errors.append(f"service {name}: depends_on redis must be service_healthy")
    for name in ("backend", "worker", "beat"):
        if _dep_condition(name, "migrate") != "service_completed_successfully":
            errors.append(f"service {name}: depends_on migrate must be service_completed_successfully")
    if _dep_condition("nginx", "backend") != "service_healthy":
        errors.append("nginx: depends_on backend must be service_healthy")

    # 7) 迁移机制
    migrate_cmd = migrate.get("command")
    if not (isinstance(migrate_cmd, list) and "alembic" in migrate_cmd and "upgrade" in migrate_cmd and "head" in migrate_cmd):
        errors.append(f"migrate command must run 'alembic upgrade head' (got {migrate_cmd!r})")

    # 8) 资源限制
    for name in required & set(services):
        deploy = (services.get(name) or {}).get("deploy") or {}
        limits = ((deploy.get("resources") or {}).get("limits")) or {}
        if not limits.get("memory") or not limits.get("cpus"):
            errors.append(f"service {name}: deploy.resources.limits must set cpus + memory")

    # 9) 构建文件存在
    backend_build = (services.get("backend") or {}).get("build") or {}
    bdf = backend_build.get("dockerfile")
    if bdf:
        p = (REPO / "backend" / bdf).resolve()
        if not p.exists():
            errors.append(f"backend dockerfile not found: {p}")
    fe_build = (services.get("frontend") or {}).get("build") or {}
    fedf = fe_build.get("dockerfile")
    if fedf:
        p = (REPO / "frontend" / fedf).resolve()
        if not p.exists():
            errors.append(f"frontend dockerfile not found: {p}")
    nginx_build = (services.get("nginx") or {}).get("build") or {}
    ngdf = nginx_build.get("dockerfile") or "Dockerfile"
    ngctx = nginx_build.get("context") or "."
    p = (REPO / ngctx / ngdf).resolve()
    if not p.exists():
        errors.append(f"nginx dockerfile not found: {p}")
    nginx_conf = (REPO / "nginx" / "conf.d" / "default.conf")
    if not nginx_conf.exists():
        errors.append(f"nginx config not found: {nginx_conf}")

    # 10) 固定基础镜像（无 latest）
    for name in ("mysql", "redis"):
        image = str((services.get(name) or {}).get("image") or "")
        if not _image_tag_ok(image):
            errors.append(f"service {name} image not pinned (avoid :latest): {image!r}")

    # 11) 明文密钥启发式
    for name, svc in services.items():
        env = _env_map(svc or {})
        for k, v in env.items():
            s = str(v)
            if "$" in s or s in ("true", "false") or s.replace(".", "", 1).isdigit():
                continue
            if len(s) >= 40:
                errors.append(f"service {name}: env {k} looks like inline secret (len={len(s)})")

    # 输出摘要
    for name in sorted(required & set(services)):
        svc = services[name]
        print(f"[validate_compose] {name}: healthcheck={'yes' if 'healthcheck' in svc else 'N/A'}, "
              f"restart={svc.get('restart')!r}, nets={svc.get('networks')}")

    if errors:
        print("\n[validate_compose] FAIL:")
        for e in errors:
            print("  -", e)
        sys.exit(1)
    print(
        "[validate_compose] RESULT: PASS — 7 业务服务 + migrate；healthcheck/restart/私网/卷/健康依赖/"
        "迁移机制/资源限制/构建文件/固定镜像/无明文密钥 全部通过"
    )


if __name__ == "__main__":
    main()
