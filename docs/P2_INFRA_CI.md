# P2-003 真实基础设施 CI 验证（GitHub Actions 骨架）

> 任务：P2-003（《Shopee Taiwan 专项任务书》）。本轮**只交付 CI 骨架**，不跑通真实 CI。
> 执行：Backend。范围：仅 `.github/workflows/infra-integration.yml`、`docs/P2_INFRA_CI.md`、`scripts/ci/**`；不改业务代码。

## 1. 状态声明（重要）
- 工作流文件已**静态校验通过**（YAML 解析 + 结构断言 + 所有 Python 步骤脚本 `py_compile` 通过）。
- **GitHub Actions 真实运行 NOT VERIFIED**：本机无 Docker、无远端 runner；真实 CI 需 CTO 提供 GitHub 仓库并 push/手动触发。
- `actionlint` 本机**不可用**（未安装；WSL/Hyper-V 不可用无法临时获取），故以 PyYAML + 自定义结构校验替代（见 §6）。
- `bash` 语法本机无法执行（WSL `HCS_E_SERVICE_NOT_AVAILABLE`），`assert_failclosed.sh` 仅人工审阅（简单脚本）。

## 2. 工作流概览 `.github/workflows/infra-integration.yml`

- Runner：`ubuntu-latest`。
- Service 容器：
  - `mysql:8.0`（health: `mysqladmin ping`，retries 30）
  - `redis:7`（health: `redis-cli ping`，retries 30）
- Python：`actions/setup-python@v5` → **3.12**，pip 缓存 `backend/requirements*.txt`。
- 关键步骤（顺序）：
  1. 安装系统工具 `redis-tools`（提供 `redis-cli`）。
  2. 安装 Python 依赖：`pip install -c constraints.txt -r requirements-dev.txt` + `pip check`。
  3. 等待 MySQL/Redis 健康（`scripts/ci/wait_services.py`）。
  4. **真实 MySQL 8** 上 `alembic upgrade head`（`DATABASE_URL=mysql+pymysql://...`；脚本断言 dialect=mysql，禁止 SQLite 替代）+ `verify_mysql_tables.py`（断言关键表 + alembic_version）。
  5. 启动 backend（uvicorn 后台）并断言 `/health/live` 200。
  6. `redis-cli -h 127.0.0.1 ping` → 断言 `PONG`。
  7. 启动 Celery worker（`--pool=solo`）→ `wait_worker.py` → `run_celery_task.py`（`ping_task.delay().get()` **真实异步任务**断言 `pong=True`）。
  8. 断言 `/health` 三项（db/redis/worker）均 ok（HTTP 200）。
  9. `check_encryption.py`：真实 MySQL 写入 Token → 直查库为密文、ORM 读回明文。
  10. `check_redis_dedup.py`：两个 Redis 连接模拟多实例，对同一 OAuth code `SET NX`：首个成功、第二个失败。
  11. 多租户隔离 pytest：`pytest tests/test_tenant_isolation.py -q`。
  12. **fail-closed**：`APP_ENV=production` 且 `env -u CREDENTIAL_ENCRYPTION_KEY -u LICENSE_CODE_PEPPER -u AUTH_JWT_SECRET` 启动 uvicorn，断言非零退出/报错（`assert_failclosed.sh`）。
  13. 失败时 dump backend/worker 日志；`always()` 停止后台进程。

## 3. 触发条件
- `workflow_dispatch`（手动）。
- `push` 到 `main`/`develop`（限 `backend/**`、`alembic/**`、`docker-compose.yml`、本 workflow 变更）。
- `pull_request`（同上路径）。
- 并发组 `infra-integration-${github.ref}`，`cancel-in-progress: true`。

## 4. 所需 GitHub Secrets（Repository → Settings → Secrets and variables → Actions）
| Secret | 说明 |
|---|---|
| `CI_CREDENTIAL_ENCRYPTION_KEY` | 平台 Token 加密主密钥（Fernet key 或口令；CI 可用固定测试值） |
| `CI_LICENSE_CODE_PEPPER` | 激活码 Hash pepper |
| `CI_AUTH_JWT_SECRET` | JWT HS256 签名密钥 |

> 说明：PR 来自 **fork** 时 GitHub 不传递 secrets，主流程会因缺密钥 fail-closed 失败——这是预期安全行为；可在受信任分支/同仓库 PR 或 `workflow_dispatch` 触发。

## 5. 本地等价命令（有 Docker 的 Linux/CI 环境）
```bash
# 1) 启动依赖（也可用根目录 docker compose，只起 mysql/redis）
docker run -d --name ci-mysql -e MYSQL_ROOT_PASSWORD=root -e MYSQL_DATABASE=crossborder \
  -e MYSQL_USER=crossborder -e MYSQL_PASSWORD=crossborder -p 3306:3306 mysql:8.0
docker run -d --name ci-redis -p 6379:6379 redis:7

# 2) 环境变量
export PYTHONPATH="$(pwd)/backend"
export APP_ENV=development
export DATABASE_URL="mysql+pymysql://crossborder:crossborder@127.0.0.1:3306/crossborder?charset=utf8mb4"
export REDIS_URL="redis://127.0.0.1:6379/0"
export CELERY_BROKER_URL="redis://127.0.0.1:6379/0"
export CELERY_RESULT_BACKEND="redis://127.0.0.1:6379/1"
export CREDENTIAL_ENCRYPTION_KEY="ci-test-fernet-key"
export LICENSE_CODE_PEPPER="ci-test-pepper"
export AUTH_JWT_SECRET="ci-test-jwt"
export SECURITY_CONFIG_STRICT=true

# 3) 依赖
cd backend && python -m pip install -c constraints.txt -r requirements-dev.txt && python -m pip check && cd ..

# 4) 依次执行（与 workflow 相同脚本）
python scripts/ci/wait_services.py
( cd backend && python -m alembic -c alembic.ini upgrade head && python -m alembic -c alembic.ini current && python ../scripts/ci/verify_mysql_tables.py )
( cd backend && nohup python -m uvicorn app.main:app --port 8000 >/tmp/backend.log 2>&1 & echo $! >/tmp/backend.pid )
redis-cli -h 127.0.0.1 ping
( cd backend && nohup celery -A app.celery_app.celery_app worker --loglevel=info --pool=solo >/tmp/worker.log 2>&1 & echo $! >/tmp/worker.pid )
python scripts/ci/wait_worker.py && python scripts/ci/run_celery_task.py
python scripts/ci/check_encryption.py
python scripts/ci/check_redis_dedup.py
( cd backend && python -m pytest tests/test_tenant_isolation.py -q )
( cd backend && bash ../scripts/ci/assert_failclosed.sh )
```

## 6. 静态校验（本机真实执行）
- `python scripts/ci/validate_workflow.py` → **OK**：
  - YAML 可解析；`jobs.infra` 存在；`services=mysql,redis`；`steps=16`；
  - 断言覆盖：alembic(real mysql) / health / redis-cli / celery real async / token encryption / redis setnx dedup / tenant pytest / fail-closed；
  - 断言包含 3 个 secret 引用（`CI_CREDENTIAL_ENCRYPTION_KEY` / `CI_LICENSE_CODE_PEPPER` / `CI_AUTH_JWT_SECRET`）。
- `python -m py_compile scripts/ci/*.py` → **exit 0**（所有 CI Python 脚本语法通过）。
- `actionlint`：**NOT AVAILABLE**（本机未安装）；无法执行。建议在 CI 中增加 `actionlint` 步骤（见下）。
- `bash -n assert_failclosed.sh`：本机 WSL 不可用（HCS），**未执行**；脚本简单（env -u + uvicorn + grep 断言）。

可选（在有网络的 CI 中）加入 actionlint：
```yaml
- name: actionlint
  uses: raven-actions/actionlint@v2
```

## 7. 未验证项（NOT VERIFIED）
1. GitHub Actions **真实运行**（需 CTO 提供仓库 + push/手动触发）。
2. 真实 MySQL8/Redis7/Celery worker 端到端（本机无 Docker/虚拟化，见 `docs/runlogs/P1-002-summary.md`）。
3. actionlint 静态校验（本机不可用）。
4. `assert_failclosed.sh` 的实际退出码/日志（仅人工审阅）。
