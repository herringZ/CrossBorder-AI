# P1-002 真实基础设施运行 — 尝试记录与结论

> 任务：P1-002 用 docker compose 启动 MySQL8 / Redis / Backend / Worker，验证 /health 三项 up、MySQL 连接、Alembic 迁移落库、Redis 连接、Celery Worker 真实执行测试任务。
> 结论：**本机 Docker 引擎不可用，真实容器链路未验证（NOT verified）**。已完成编排校验、真实迁移（SQLite 替身）、后端启动验证，并保留原始命令/错误日志与可复现步骤。**未伪造任何“已通过”。**

## 1. 环境事实（真实采集）
- 时间：2026-12-05（见各 log 文件内时间戳）；主机 HERRING；OS Windows NT 10.0.22621。
- `HypervisorPresent = False`（未启用硬件虚拟化）。
- Docker CLI：28.3.0；Compose：v2.38.1-desktop.1。
- WSL：`docker-desktop` 发行版 **Stopped**；尝试启动报 `Wsl/Service/CreateInstance/CreateVm/HCS/HCS_E_SERVICE_NOT_AVAILABLE`。
- `docker info` Server 段：`error during connect: Get "http://%2F%2F.%2Fpipe%2FdockerDesktopLinuxEngine/v1.51/info": open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`

原始日志：
- [`P1-002-docker-attempt.log`](P1-002-docker-attempt.log)
- [`P1-002-local-partial.log`](P1-002-local-partial.log)

## 2. 执行的命令与真实结果

| 命令 | 结果 |
|---|---|
| `docker compose config --quiet` | **exit 0**（编排文件合法） |
| `docker compose config --services` | `redis / mysql / worker / backend`（4 服务解析正确） |
| `docker compose build` | **exit 1** — `error during connect: Head ".../dockerDesktopLinuxEngine/_ping": open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.` |
| `docker compose up -d` | **exit 1** — `unable to get image 'redis:7-alpine': error during connect: Get ".../images/redis:7-alpine/json": open //./pipe/dockerDesktopLinuxEngine: ... not found` |
| `docker compose ps` | **exit 1** — 同一 pipe 不存在错误（引擎未运行） |
| `docker info` | Server 段报 pipe 不存在 |
| `wsl -d docker-desktop -e /bin/true` | `HCS_E_SERVICE_NOT_AVAILABLE` |

> 说明：`docker compose config` 通过仅代表**编排语法/服务定义正确**，**不代表容器已启动**。

## 3. 本地可得验证（替代证据，明确非 MySQL）
见 [`P1-002-local-partial.log`](P1-002-local-partial.log)：
- `alembic upgrade head`（`DATABASE_URL=sqlite:///...` **SQLite 替身，非 MySQL**）→ exit 0；迁移链 `0001→0002→0003→0004` 全部执行；`alembic_version=0004_audit_approval`；15 张表（含 audit_logs / approval_requests）。
- 后端 `uvicorn` 启动（SQLite + 三把密钥通过 fail-closed）：
  - `GET /health/live` → **200** `{"status":"ok",...}`
  - `GET /health` → **503**：`db: ok (SELECT 1 成功, SQLite)`、`redis: down`、`worker: down`（无 Redis/Worker，符合预期降级）。
- `pytest`（Python 3.12.13）→ **39 passed, 3 skipped**（全量；见 pytest 输出）。

> 以上证明：后端可启动、健康检查与降级、迁移脚本可执行；**但 MySQL 8 / Redis / Celery 真实容器链路未验证**。

## 4. 复现步骤（在启用虚拟化 / 有 Docker 引擎的机器上）

1. 启用虚拟化：BIOS 打开 VT-x/AMD-V；Windows 启用「虚拟机平台/WSL2」；`wsl --install`；安装并启动 Docker Desktop（Linux 容器）。
2. 准备环境：仓库根 `Copy-Item .env.example .env`（默认 development 占位密钥；生产改为真实密钥）。
3. 一键验证：
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts/verify_infra.ps1
   # 脚本会：compose up --build -d → 等 /health 200 → docker compose ps
   #        → backend 容器内 alembic upgrade head → redis-cli ping → celery inspect ping → tail 日志
   ```
4. 手工等价命令：
   ```powershell
   docker compose up --build -d
   docker compose ps
   curl http://127.0.0.1:8000/health          # 期望 checks db/redis/worker 全 ok
   docker compose exec -T backend python -m alembic -c alembic.ini upgrade head
   docker compose exec -T redis redis-cli ping   # 期望 PONG
   docker compose exec -T backend python -c "from app.celery_app import celery_app; print(celery_app.control.inspect(timeout=5).ping())"
   docker compose logs --tail=100 backend worker
   ```
   验收标准：`/health` 返回 200 且 `checks.db/redis/worker` 均为 `ok`；worker 日志出现 `celery@... ready`。

## 5. CI 方案（无本机 Docker 的替代）
在 CI（如 GitHub Actions）使用 service 容器：
```yaml
services:
  mysql:
    image: mysql:8.0
    env: { MYSQL_ROOT_PASSWORD: root, MYSQL_DATABASE: crossborder, MYSQL_USER: crossborder, MYSQL_PASSWORD: crossborder }
    ports: ["3306:3306"]
    options: --health-cmd="mysqladmin ping -h127.0.0.1 -uroot -proot" --health-interval=10s --health-retries=10
  redis:
    image: redis:7-alpine
    ports: ["6379:6379"]
steps:
  - run: pip install -c backend/constraints.txt -r backend/requirements-dev.txt
  - run: alembic -c backend/alembic.ini upgrade head   # 需在 backend/ 目录或调整路径
    env: { DATABASE_URL: mysql+pymysql://crossborder:crossborder@127.0.0.1:3306/crossborder?charset=utf8mb4 }
  - run: uvicorn app.main:app --port 8000 & sleep 3 && curl -f http://127.0.0.1:8000/health
    working-directory: backend
  - run: celery -A app.celery_app.celery_app worker --loglevel=info & sleep 5
    working-directory: backend
```

## 6. 状态声明
- 编排文件：**校验通过**（`docker compose config`）。
- 容器真实运行 / MySQL8 / Redis / Celery：**未验证（本机 Docker 不可用）**。
- 迁移脚本：**已真实执行（SQLite 替身）**，MySQL 落库待有 Docker/DB 环境复验。
- 后端服务可启动与健康检查降级：**已验证（SQLite 替身）**。
