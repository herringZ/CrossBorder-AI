# scripts/infra — 本地真实基础设施验证（无 Docker 兜底）

本目录提供一组**可复用**的 PowerShell 验证脚本，用于在没有 Docker 的 Windows 主机上，
直接拉起**真实二进制**（Python 3.12 / MySQL 8 Community Server / Redis for Windows / Celery+Beat）
并执行 CTO TASK-04 的真实验收项。所有脚本**只做验证**，不修改业务代码。

> 原则：**能测则测；无法取得真实服务时如实输出 `NOT VERIFIED`，绝不伪造 PASS。**

## 脚本一览

| 脚本 | 验证内容 | 依赖 |
|---|---|---|
| `verify_python312.ps1` | 真实 Python 3.12 venv + 安装 backend 依赖 + 跑 `backend` 与 `qa` 两套 pytest | Python 3.12（可自动用 DSH 内置 3.12） |
| `verify_mysql8.ps1` | 真实 MySQL 8.0.x：Alembic **全量迁移 0001→HEAD（自动识别，含 P2.8 新迁移 0010）**、schema(NOT NULL/索引/FK/全部租户表 organization_id/PII DSR/设备表)、`audit_grants.sql`、运行账号 vs 迁移账号分离、`audit_logs` UPDATE/DELETE 必败、**并发一致性（并发设备登记/配对消费/撤销/DSR 删除领取）** | 需要下载 MySQL8 zip（脚本经 BITS 自动下载） |
| `verify_redis.ps1` | 真实 Redis：连接/缓存读写/分布式锁/多实例 SETNX 去重/断连与恢复 + **限流（app 真实 RedisRateLimitStore INCR+EXPIRE/多实例共享/窗口/阈值）+ 故障暴露 + 身份接口 fail-closed 策略实测** | 需要下载 Redis Windows 版（GitHub 较慢） |
| `verify_celery_beat.ps1` | 真实 Celery Worker + Beat：真实异步任务、beat 调度断言、重试、幂等、PII 清理默认关闭/开启后生效、租户隔离（真实 worker + 真实 MySQL） | 需 Redis + MySQL 就绪（先跑上面两个） |
| `verify_celery_resilience.ps1` | 真实 Celery 韧性：**多 worker 并发分摊、worker 重启后可用、broker 断连即报错 + 恢复后重连** | 需 Redis（本地缓存的 redis-server） |
| `verify_p2.9_sync_reliability.ps1` | **P2.9**：真实 MySQL8 同步**唯一约束/幂等 upsert/SKU/库存快照/断点续传+游标 advance-after-commit/对账守恒/并发/事务原子性（22 checks）** + 真实 Redis 同步锁（互斥/TTL/安全释放/多实例/重复投递/断连/恢复）+ Compose/CI 静态校验 | 需缓存 MySQL8 + Redis |
| `verify_celery_resilience_p29.ps1` | **P2.9**：Celery 并发/重启/断连恢复（**私有队列 `p29infra`** 隔离共享主机外部并发验证进程干扰） | 需缓存 redis-server |
| `run_web_e2e.ps1` | **P2.9**：真实构建前端 `frontend/dist` + 真实后端 `uvicorn app.main:app` + 真实 MySQL 的**浏览器 E2E**（静态 + `/api` 反代 5188→8020）；`-Stop` 收尾 | 需缓存 MySQL8（Redis 可选，memory 限流/吊销后端） |
| `run_all.ps1` | 依次执行以上全部 + Compose/CI 静态校验并汇总 | 全部 |

辅助探针（Python）：`probes/mysql_schema_audit.py`、`probes/mysql_concurrency_probe.py`（并发一致性）、`probes/redis_probe.py`、`probes/redis_ratelimit_probe.py`（限流/策略）、`probes/celery_resilience_app.py`+`client.py`（韧性）、`probes/validate_compose.py`（compose 静态校验）、`probes/celery_probe_*`、`probes/pii_cleanup_probe.py`、`probes/celery_tenant_probe_*`。CI 工作流静态校验：`scripts/ci/validate_ci_workflows.py`。

P2.9 新增探针：`probes/mysql_sync_probe.py`（真实 MySQL 同步可靠性 22 checks）、`probes/redis_sync_lock_probe.py`（真实 Redis 驱动 `RedisSyncLockStore`）、`probes/celery_p29_client.py`（私有队列 Celery 韧性客户端）、`probes/web_e2e_proxy.py`（静态 + `/api` 反代的浏览器 E2E 反代）。

辅助探针（Python）位于 `probes/`；公共函数在 `lib_infra.ps1`（含 BITS 下载、端口等待、Python3.12 解析）。

## 快速开始

```powershell
# 若系统执行策略限制脚本，先允许当前进程：
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force

# 一键全跑（较慢：需下载 MySQL/Redis）
pwsh -ExecutionPolicy Bypass -File scripts/infra/run_all.ps1

# 或单独运行（推荐首次）
pwsh -ExecutionPolicy Bypass -File scripts/infra/verify_python312.ps1
pwsh -ExecutionPolicy Bypass -File scripts/infra/verify_mysql8.ps1 -ReuseInit
pwsh -ExecutionPolicy Bypass -File scripts/infra/verify_redis.ps1
pwsh -ExecutionPolicy Bypass -File scripts/infra/verify_celery_beat.ps1
```

## 环境变量（均可选）

| 变量 | 默认 | 说明 |
|---|---|---|
| `CB_INFRA_ROOT` | `%USERPROFILE%\.cb-infra-verify` | 下载/数据目录/日志根目录 |
| `CB_MYSQL_PORT` | `3307` | MySQL 端口（避开默认 3306） |
| `CB_REDIS_PORT` | `6380` | Redis 端口（避开默认 6379） |
| `CB_MYSQL_VERSION` | `8.0.37` | MySQL 8.0.x 补丁版本 |
| `CB_PYTHON312` | 自动探测 | 真实 Python 3.12 解释器路径 |

## 退出码约定

- `0` = PASS（真实验证通过）
- `1` = FAIL（真实执行出现断言失败）
- `2` = NOT VERIFIED（无法取得真实二进制/服务；报告里如实标注）

## 说明与边界

- MySQL/Redis 均为**真实服务器进程**（非 mock、非 fakeredis、非 SQLite 替代）；脚本会断言 dialect=mysql、`SELECT VERSION()` 为 8.x。
- MySQL zip 不含 MSVC 运行时，脚本会从本机已有 VC++ 运行时（如内置 JDK/Python 目录）复制 `vcruntime140*.dll`/`msvcp140.dll` 到 `mysqld.exe` 旁；若本机缺失则如实失败。
- GitHub release 下载在部分网络下很慢，`verify_redis.ps1` 使用 BITS 断点续传；若长时间无法下载将报 NOT VERIFIED（不伪造）。
- 所有账号口令仅为**一次性本地验证实例**的开发占位值，绝不可用于任何真实环境。
