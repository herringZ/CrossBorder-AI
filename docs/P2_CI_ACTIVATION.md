# P2-FIX-03 · GitHub Actions 真实验证 —— 激活条件与说明

> 任务：P2-FIX-03（CTO）。检查/完善 `.github/workflows/infra-integration.yml`；无远端则列激活条件，**不伪造任何 Run URL / 日志 / 结果**。
> 执行：Backend。仅改 `.github/**`、`scripts/ci/**`、`docs/P2_CI_ACTIVATION.md`。

## 1. 当前状态：无法真跑（NOT VERIFIED）
- 本机 **`git remote -v` 为空**（无 GitHub 远端）；无远端仓库 → 无法触发/观测 GitHub Actions。
- 本机无 Docker/无虚拟化（`HypervisorPresent=False`，WSL `HCS_E_SERVICE_NOT_AVAILABLE`），也无法本地等价跑起 MySQL8/Redis7 容器。
- **因此：Actions 实跑 = NOT VERIFIED。以下 Run URL / 日志均为占位，待提供远端后回填，严禁伪造。**

| 占位项 | 值（待回填） |
|---|---|
| Run URL | `https://github.com/<OWNER>/<REPO>/actions/runs/<RUN_ID>`  ← **待提供远端后回填** |
| Workflow 文件 | `https://github.com/<OWNER>/<REPO>/blob/<BRANCH>/.github/workflows/infra-integration.yml` ← **待回填** |
| Job 日志 | `<待回填：gh run view <RUN_ID> --log 输出>` ← **待回填** |

## 2. 本次对 workflow 的检查与完善
- 检查覆盖（均已存在并保留）：
  - 真实 `mysql:8.0` service（mysqladmin 健康检查）+ `redis:7` service（redis-cli 健康检查）；
  - Python 3.12（setup-python@v5）；
  - **真实 MySQL8** 上 `alembic upgrade head`（`verify_mysql_tables.py` 断言 dialect=mysql，禁止 SQLite 替代）；
  - Celery Worker 真实异步任务（`run_celery_task.py`：`ping_task.delay().get()`）；
  - **Celery Beat 调度器**（`check_celery_beat.py`：断言 `pii-cleanup-daily` 配置 + beat 进程启动）；
  - Token 加密落库/解密（`check_encryption.py`）；
  - Redis SET NX OAuth code 幂等去重（`check_redis_dedup.py`）；
  - 多租户隔离 pytest（`tests/test_tenant_isolation.py`）；
  - 缺密钥 fail-closed（`assert_failclosed.sh`，`env -u` 三密钥 + `APP_ENV=production` 断言非零/报错）。
- 本次完善：
  1. 增加 `jobs.infra.timeout-minutes: 30`（防止异常挂起）。
  2. 增加前置步骤 **Preflight - required secrets present**：三把必需密钥 env 任一为空即 `::error::` 并 `exit 1`（在编排层提前 fail-closed，避免跑到一半才失败）。
  3. **补齐 Celery Beat 验证**：新增工作流步骤 + `scripts/ci/check_celery_beat.py`（后台启动 beat，断言 `pii-cleanup-daily` @03:00 配置与 beat 启动日志）。
  4. 明确 **Redis SET NX 幂等**断言已存在（`check_redis_dedup.py`：两连接 SET NX，首个成功/第二个失败），无需新增。

## 3. 负责人需提供的条件（Activation Prerequisites）
1. **GitHub 仓库/远端**：一个可用的 GitHub 仓库，并配置 `origin` 远端。
2. **push 权限**：仓库写权限（或允许从受信任分支 push / 触发 Actions）。
3. **目标分支**：`main`（或 `develop`；workflow 触发条件已含两者）。
4. **仓库 Secrets（3 个）**（Settings → Secrets and variables → Actions → New repository secret）：
   - `CI_CREDENTIAL_ENCRYPTION_KEY`
   - `CI_LICENSE_CODE_PEPPER`
   - `CI_AUTH_JWT_SECRET`
   > 注意：来自 fork 的 PR 不传递 secrets，主流程会因 Preflight/ fail-closed 失败（预期安全行为）。
5. **Actions 已启用**（仓库 Settings → Actions → Allow all actions）。

## 4. 激活步骤（远端就绪后）
```bash
# 1) 配置远端（示例）
git remote add origin https://github.com/<OWNER>/<REPO>.git
# 2) 推送目标分支
git push -u origin main           # 或 develop

# 3) 设置 3 个 secrets（二选一）
#    A. GitHub UI: Settings → Secrets and variables → Actions
#    B. gh CLI:
gh secret set CI_CREDENTIAL_ENCRYPTION_KEY --body "<value>"
gh secret set CI_LICENSE_CODE_PEPPER --body "<value>"
gh secret set CI_AUTH_JWT_SECRET --body "<value>"

# 4) 触发工作流
gh workflow run infra-integration.yml --ref main      # 手动 workflow_dispatch
# 或：push 到 main/develop（路径命中 backend/** 等时自动触发）

# 5) 观察并回填 Run URL / 日志
gh run list --workflow infra-integration.yml
gh run watch <RUN_ID>
gh run view <RUN_ID> --log > docs/runlogs/P2-CI-<RUN_ID>.log   # 回填真实日志
```

## 5. 预期断言清单（工作流通过标准）
| # | 断言 | 判定 |
|---|---|---|
| 1 | Preflight 三 secrets 存在 | 否则 ::error:: 并失败 |
| 2 | MySQL 8 / Redis 7 服务健康 | wait_services.py 成功 |
| 3 | **真实 MySQL8** `alembic upgrade head` | exit 0；`verify_mysql_tables.py` 断言 dialect=mysql + 关键表 + alembic_version |
| 4 | Backend `/health/live` | HTTP 200 |
| 5 | `redis-cli ping` | PONG |
| 6 | Celery worker 真实异步任务 | `ping_task.delay().get()` 返回 `pong=True` |
| 6b | **Celery Beat 调度器** | beat 进程启动且 `pii-cleanup-daily`（app.tasks.pii_cleanup @03:00）配置存在（check_celery_beat.py） |
| 7 | `/health` 三项 (db/redis/worker) | HTTP 200 且均 ok |
| 8 | Token 加密落库 | 直查库为密文、ORM 读回明文（check_encryption.py） |
| 9 | Redis 多实例 OAuth code 去重 | 首个 SET NX 成功、第二个失败（check_redis_dedup.py） |
| 10 | 多租户隔离 pytest | `tests/test_tenant_isolation.py` 全过 |
| 11 | 缺密钥 fail-closed | 进程非零退出/日志含 `SecurityConfigError/缺少必需安全密钥`（assert_failclosed.sh） |

## 6. 本机静态校验（真实执行，可复现）
```
$ python scripts/ci/validate_workflow.py
[validate_workflow] OK
  triggers={'workflow_dispatch': None, 'push': {...}, 'pull_request': {...}}
  services=['mysql', 'redis']
  steps=18
  checks=alembic(real mysql)/health/redis-cli/celery/beat/encryption/dedup/tenant/fail-closed

$ python -m py_compile scripts/ci/*.py
exit 0

$ git remote -v
(空, 0 行)  → 无远端，故 Actions 实跑 NOT VERIFIED
```
- `actionlint`：本机未安装（NOT AVAILABLE）；建议远端 CI 增加 `raven-actions/actionlint@v2`。
- 以上仅证明 **YAML 可解析 + 结构/脚本语法正确**，**不代表工作流已在 GitHub 真实跑通**。

## 7. 状态声明
- Workflow / scripts 静态校验：**PASSED（本机）**。
- GitHub Actions 实跑：**NOT VERIFIED**（无远端、无 runner）。
- Run URL / 日志 / 结果：**待提供远端后回填**（占位见 §1），**本轮不得视为已通过**。
