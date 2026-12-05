# CrossBorder AI · Backend（阶段 0）

最小可运行后端工程：FastAPI + SQLAlchemy 2 + Alembic + MySQL 8 + Redis + Celery + pytest。

## 目录

```
backend/
├── app/                   # 应用代码（见 docs/ARCHITECTURE.md）
├── alembic/               # 数据库迁移（0001_baseline -> 0002_core_domain_models）
├── tests/                 # pytest 用例
├── requirements.txt           # 运行时直接依赖（精确 pin）
├── requirements-dev.txt       # 运行时 + 测试依赖（精确 pin）
├── requirements.lock.txt      # 3.12 实测的完整传递依赖锁定
├── constraints.txt            # 关键共享库版本约束（防漂移）
├── pytest.ini
└── Dockerfile             # python:3.12-slim，非 root
```

## 环境与依赖（Python 3.12 · 依赖锁定）

统一运行时口径：**Python 3.12**（Docker 镜像 `python:3.12-slim` 同口径）。**禁止把本项目依赖装进全局 Python**，一律使用仓库内独立 venv 或容器，避免全局版本漂移。

| 文件 | 作用 |
|---|---|
| `requirements.txt` | 运行时直接依赖，全部精确 `==` 锁定 |
| `requirements-dev.txt` | 运行时 + 测试依赖（pytest / httpx），精确锁定 |
| `requirements.lock.txt` | CPython 3.12.13 环境 `uv pip freeze` 生成的完整传递依赖锁定，可复现重建 |
| `constraints.txt` | 关键共享库（fastapi / starlette / pydantic / httpx / sqlalchemy 等）版本约束，安装时施加，防止跨组件/全局漂移（对应 **QA SEC-001**） |

### 一键创建独立环境（推荐）

```powershell
# 在仓库根目录执行；默认创建 backend/.venv 并安装 dev 依赖（含 constraints）
pwsh scripts/setup_env.ps1

# 仅运行时依赖 / 强制重建
pwsh scripts/setup_env.ps1 -RuntimeOnly
pwsh scripts/setup_env.ps1 -Clear
```

脚本选择解释器顺序：`uv` 提供的 CPython 3.12 → `py -3.12` → `python`（必须 3.12）；均不可用时报错并提示 Docker/CI 方案。安装后自动执行 `pip check`。

### 手动安装 / 重建

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -c constraints.txt -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -v
```

> 若要完全复刻已验证环境：`pip install -r requirements.lock.txt`。

### 环境校验

```powershell
.\.venv\Scripts\python.exe --version        # 期望 Python 3.12.x
.\.venv\Scripts\python.exe -m pip check     # 期望 "No broken requirements found."
```

### 无法安装 Python 3.12 时的 Docker/CI 方案

- 本地用容器（镜像已固定 3.12）：
  ```powershell
  docker build -t crossborder-backend ./backend
  docker run --rm crossborder-backend python -m pytest -v
  ```
- CI 使用 `python:3.12-slim` 或 `actions/setup-python@v5 with python-version: '3.12'`，`pip install -c constraints.txt -r requirements-dev.txt` 后跑 pytest。
- 禁止为跑测试而把仓库依赖装进全局 Python 以“凑版本”。

## 起服务（本地需可达 MySQL/Redis）

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# 无中间件时 /health 返回 503（预期降级）
```

## 数据库迁移

```powershell
cd backend
.\.venv\Scripts\python.exe -m alembic -c alembic.ini upgrade head
.\.venv\Scripts\python.exe -m alembic -c alembic.ini history
```

## 一键容器启动（需 Docker 引擎可用）

> **必需密钥（fail-closed · DEP-1 修复）**：`backend` / `worker` 在 compose `environment` 中
> 显式要求 `CREDENTIAL_ENCRYPTION_KEY` / `LICENSE_CODE_PEPPER` / `AUTH_JWT_SECRET`
> （使用 `${VAR:?...}` 语法）。缺失时 `docker compose config/up` 会**直接报错**，
> 而不是等容器启动后才崩溃。

```powershell
# 在仓库根目录
Copy-Item .env.example .env    # 必须包含上述三把密钥（dev 用占位值，生产用真实高熵值）
docker compose config --quiet  # 校验：缺密钥会非零退出并提示缺失变量
docker compose up --build -d
docker compose ps
curl http://127.0.0.1:8000/health
docker compose down
```

> `env_file: .env (required:false)` 仍保留，用于其它可选变量；三把必需密钥由
> `environment` 显式注入并在编排层 fail-closed。

## 健康检查

| 端点 | 说明 |
|---|---|
| `GET /health/live` | 存活探针，进程存活即 200 |
| `GET /health` | 就绪检查（db/redis/worker），任一失败返回 503 |

## 本机环境限制（如实记录）

当前执行环境 `HypervisorPresent=False`，未启用硬件虚拟化，WSL2 的 `docker-desktop` 发行版无法启动
（`Wsl/Service/CreateInstance/CreateVm/HCS/HCS_E_SERVICE_NOT_AVAILABLE`），因此 **Docker 引擎无法启动，
`docker compose up` 无法在本机实际运行**。已通过 `docker compose config` 校验编排文件正确性；
在启用 BIOS/OS 虚拟化的机器上按上文命令即可复现。未在本机跑通的容器链路不得标注为“已验证通过”。
