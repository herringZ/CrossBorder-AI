# P2.6 Infra 真实基础设施验证报告（CTO TASK-04）

> 任务：`t1 [infra]` — Infra：Python3.12 / MySQL8 / Redis / Celery / Beat 真实验证（能测则测，否则 NOT VERIFIED）。
> 执行：Infra Agent（团队 P26-005-BIZ-006）。范围：`scripts/infra/**`、`docs/P2_6_INFRA_ACCEPTANCE.md`（不改业务代码）。
> 原则：**能测则测；无法取得真实服务时如实标 NOT VERIFIED，绝不伪造 PASS。**

## 0. 结论摘要

| 验收项 | 结论 | 真实依据（版本） |
|---|---|---|
| Python 3.12（python --version / pytest / pytest qa） | **PASS（真实执行）** | Python 3.12.14；pytest 8.3.4；backend 218 tests、qa 298 tests（296 passed/2 skipped）全绿 |
| MySQL 8（全量迁移/0007/NOT NULL/索引/FK/租户字段/最小权限/audit_logs 篡改必败/账号分离） | **PASS（真实执行）** | MySQL Community Server **8.0.37**（真实实例，非 SQLite） |
| Redis（连接/缓存/分布式锁/多实例/断连恢复） | **PASS（真实执行）** | redis-server **8.12.1**（真实进程，非 fakeredis） |
| Celery + Beat（worker/beat/任务触发/重试/幂等/PII 清理默认关闭+开启后生效） | **PASS（真实执行）** | celery 5.4.0 + 真实 Redis broker + 真实 MySQL 8 |

> **四项均在本机以真实二进制/真实进程完成验证，未使用任何 mock/fakeredis/SQLite 替代。** 详见下方逐项真实命令与真实输出。

## 1. 环境事实（先摸清，避免误判）

| 事实 | 探测结论 |
|---|---|
| OS | Windows 11（10.0.26300） |
| Docker / docker compose | **不存在**（无 Docker Desktop、无 `docker` CLI、无 WSL2 发行版） |
| 系统 MySQL / Redis | **不存在**（无服务、无 3306/6379 监听、无 CLI） |
| Python 3.12 | harness 内置运行时 **Python 3.12.14** 可用；仓库 `backend/.venv` 为 **3.13.16**（非 3.12，故另建 3.12 venv 验证） |
| 网络 | 可访问 PyPI / cdn.mysql.com / GitHub（GitHub release 很慢，MySQL CDN 快） |

因此按“能测则测”原则，用 [`scripts/infra`](../scripts/infra) 拉起**真实二进制**完成验证（MySQL 官方 Community Server zip、Redis for Windows msys2 构建）。临时根目录：`%USERPROFILE%\.cb-infra-verify`，端口 MySQL=**3307**、Redis=**6380**（避开默认端口）。

## 2. Python 3.12 真实验证（PASS）

脚本：[`scripts/infra/verify_python312.ps1`](../scripts/infra/verify_python312.ps1)（用内置 3.12.14 创建独立 venv，`pip install -c constraints.txt -r requirements-dev.txt`，`pip check` 通过，再跑两套 pytest）。

真实命令与输出（会话摘录）：

```
[py312] interpreter: C:\Users\<user>\.dsh\...\dependencies\python\python.exe
[py312] Python 3.12.14
[py312] venv python: Python 3.12.14
[py312] pytest 8.3.4
[py312] running backend pytest (backend/tests)
[py312] backend: tests=218 failures=0 errors=0 skipped=3 exit=0
[py312] running QA pytest (qa/)
[py312] qa: tests=298 failures=0 errors=0 skipped=2 exit=0
[py312] RESULT: PASS - Python 3.12 real, backend + qa suites green
SCRIPT EXIT=0
```

补充：`pip check` → `No broken requirements found.`；backend/qa 的 skip 均为环境相关既有 skip（如 Windows 不强制 POSIX 0600）。注：qa 用例数随并行任务持续增长（HEAD `57ea56d` 的 QA 矩阵提交后为 296 passed/2 skipped）；本次复跑观测 backend 218 / qa 298，均 0 failed / 0 error。

## 3. MySQL 8 真实验证（PASS）

脚本：[`scripts/infra/verify_mysql8.ps1`](../scripts/infra/verify_mysql8.ps1)（BITS 下载 MySQL 8.0.37 zip → `--initialize-insecure` → 起真实 mysqld → 建**分离账号** → `alembic upgrade head` → 应用真实 `backend/alembic/audit_grants.sql` → 结构与权限审计）。辅助探针：`probes/mysql_accounts.py`、`probes/mysql_schema_audit.py`、`probes/mysql_privilege_audit.py`，并复用既有 `scripts/ci/verify_mysql_tables.py`。

真实命令与输出（会话摘录）：

```
[mysql] server: ...\mysql-8.0.37-winx64\bin\mysqld.exe
[mysql] (1/6) create db + separate migrator/app accounts
[mysql_accounts] init-users OK: db=crossborder migrator='crossborder_migrator'@'%' app='crossborder_app'@'%' (app has no privs yet)
[mysql] (2/6) alembic upgrade head (migration account, real DDL)
0007_pii_dsr_requests (head)
[mysql] (3/6) apply backend/alembic/audit_grants.sql (runtime account minimal DML)
[mysql_accounts] apply-grants: executed 18 statement(s) from audit_grants.sql, errors=0
[mysql_accounts] SHOW GRANTS FOR 'crossborder_migrator'@'%':
    GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, DROP, REFERENCES, INDEX, ALTER ON `crossborder`.* TO `crossborder_migrator`@`%`
[mysql_accounts] SHOW GRANTS FOR 'crossborder_app'@'%':
    GRANT SELECT, INSERT ON `crossborder`.`audit_logs` TO `crossborder_app`@`%`
    GRANT SELECT, INSERT, UPDATE, DELETE ON `crossborder`.`stores` TO `crossborder_app`@`%`
    ... (逐表最小 DML；无任何 `crossborder`.* 库级 UPDATE/DELETE)
[mysql] (4/6) schema audit (NOT NULL / indexes / FK / tenant / PII DSR)
[mysql_schema_audit] server_version=8.0.37 alembic_rev=0007_pii_dsr_requests
[mysql_schema_audit] pii_dsr_requests NOT NULL columns OK
[mysql_schema_audit] pii_dsr_requests foreign keys OK
[mysql_schema_audit] pii_dsr_requests indexes OK
[mysql_schema_audit] tenant organization_id NOT NULL OK
[mysql_schema_audit] audit_logs columns OK
[mysql_schema_audit] RESULT: PASS
[mysql] (5/6) verify_mysql_tables.py (reuse ci script; migrator read)
[verify_mysql_tables] MySQL version=8.0.37
[verify_mysql_tables] tables=17 alembic_rev=0007_pii_dsr_requests
[verify_mysql_tables] OK: real MySQL schema migrated
[mysql] (6/6) privilege audit (app UPDATE/DELETE audit_logs denied; no DDL; migrator DDL ok)
[mysql_priv] app SELECT audit_logs OK (rows=0)
[mysql_priv] app INSERT audit_logs OK
[mysql_priv] app UPDATE audit_logs DENIED as expected (errno 1142)
[mysql_priv] app DELETE audit_logs DENIED as expected (errno 1142)
[mysql_priv] app CREATE TABLE (DDL) DENIED as expected (errno 1142)
[mysql_priv] migrator DDL (CREATE/DROP) OK
[mysql_priv] RESULT: PASS - runtime/migration account separation + audit_logs UPDATE/DELETE denied verified
[mysql] RESULT: PASS ...
SCRIPT EXIT=0
```

要点：
- **真实 MySQL 8.0.37**，`SELECT VERSION()`=8.0.37，非 SQLite。
- **全量迁移链** 0001→0007，`alembic current`= `0007_pii_dsr_requests (head)`；共 **17 张表**。
- **0007 PII DSR**：`pii_dsr_requests` 的 NOT NULL 列、到 `organizations/stores/approval_requests` 的 **FK**、索引（org_status/org_action/status/organization_id）均存在。
- **租户字段**：`organization_id` 在租户表均 `NOT NULL`（含 `pii_dsr_requests`）。
- **运行/迁移账号分离**：`crossborder_migrator` 持有 DDL+DML；`crossborder_app` **无 DDL、无库级 UPDATE/DELETE**，对 `audit_logs` 仅 `SELECT, INSERT`。
- **audit_logs 防篡改（实测）**：运行账号 `UPDATE` / `DELETE` `audit_logs` 均被 MySQL 拒绝（**errno 1142**），`INSERT/SELECT` 允许；`CREATE TABLE`（DDL）被拒；迁移账号可 DDL。

## 4. Redis 真实验证（PASS）

脚本：[`scripts/infra/verify_redis.ps1`](../scripts/infra/verify_redis.ps1) + 探针 [`probes/redis_probe.py`](../scripts/infra/probes/redis_probe.py)（真实 redis-server 8.12.1，非 fakeredis）。含断连/恢复：停服务器 → 断言不可达 → 重启 → 断言恢复。

真实命令与输出（会话摘录）：

```
[redis] server: ...\Redis-8.12.1-Windows-x64-msys2\redis-server.exe
[redis] (1/4) PING
[redis_probe] PING -> PONG OK
[redis] (2/4) cache / lock / multi-instance
[redis_probe] connected: redis_version=8.12.1 mode=standalone
[redis_probe] cache SET/GET/DELETE OK
[redis_probe] distributed lock mutual exclusion OK (first=True second=None)
[redis_probe] multi-instance SET NX dedup OK (first=True second=None)
[redis_probe] fresh-client reconnect OK
[redis_probe] BASIC RESULT: PASS
[redis] (3/4) disconnect: stop server, expect unreachable
[redis_probe] expected-down OK (ConnectionError: Error 10061 connecting to 127.0.0.1:6380 ...)
[redis] (4/4) recovery: restart server, expect reachable again
[redis_probe] PING -> PONG OK
[redis] RESULT: PASS - real Redis connection/cache/lock/multi-instance/disconnect verified
SCRIPT EXIT=0
```

## 5. Celery + Beat 真实验证（PASS）

脚本：[`scripts/infra/verify_celery_beat.ps1`](../scripts/infra/verify_celery_beat.ps1)（真实 Redis broker + 真实 MySQL，启动真实 worker/beat；复用既有 `scripts/ci/wait_worker.py`、`run_celery_task.py`、`check_celery_beat.py`；重试/幂等用独立探针 app `probes/celery_probe_app.py`；PII 用 `probes/pii_cleanup_probe.py` 对真实 app 任务 `app.tasks.pii_cleanup` 执行）。

真实命令与输出（会话摘录）：

```
[celery] (1/5) starting app worker and triggering real async ping task
[wait_worker] workers online: ['celery@herring']
[run_celery_task] task_id=15b92fb7-... result={'pong': True, 'task_id': '15b92fb7-...', 'hostname': 'herring', 'pid': 18468}
[run_celery_task] OK: worker executed real async task
[celery] (2/5) starting beat and asserting schedule + startup marker
[check_celery_beat] schedule OK: pii-cleanup-daily @ 03:00 (task app.tasks.pii_cleanup)
[check_celery_beat] OK: beat process started (log marker found)
[celery] (3/5) retry + idempotency (probe app on real redis broker)
[celery_probe_client] ping OK
[celery_probe_client] retry OK (succeeded after 2 retries)
[celery_probe_client] idempotency OK (first=True, duplicate=False)
[celery_probe_client] RESULT: PASS
[celery] (4/5) PII cleanup DEFAULT-OFF (seed expired row via migrator, run via app account)
[pii_probe] cleanup result: {"mode": "deidentify", "processed": 0, "skipped": true, "reason": "PII_CLEANUP_ENABLED is not true; PII_LEGAL_ACK missing (legal confirmation required)"}
[pii_probe] DEFAULT-OFF path OK: cleanup skipped, processed=0, row untouched
[celery] (5/5) PII cleanup ENABLED (PII_CLEANUP_ENABLED=true + PII_LEGAL_ACK)
[pii_probe] cleanup result: {"mode": "deidentify", "processed": 1, "by_organization": {"3": 1}}
[pii_probe] seeded row status=deidentified buyer_name=None buyer_phone=None
[pii_probe] ENABLED path OK: expired row deidentified, PII cleared, processed>=1
[celery] RESULT: PASS - real worker/beat/async-task/retry/idempotency + PII cleanup default-off/enabled verified
SCRIPT EXIT=0
```

要点：
- **真实异步任务**：`ping_task.delay().get()` 经真实 Redis broker 由真实 worker 执行，返回 `pong=True`（含真实 hostname/pid）。
- **Beat**：真实 beat 进程启动（日志含 `beat: Starting`），调度表含 `pii-cleanup-daily @03:00 → app.tasks.pii_cleanup` 与 `token-refresh @*/30`。
- **重试**：`flaky` 任务失败两次后由 Celery `self.retry` 重试成功（retries=2）。
- **幂等**：`idem` 同一 job_id 两次执行 `SET NX`：first=True、duplicate=False。
- **PII 清理默认关闭**：默认 `PII_CLEANUP_ENABLED` 未开 + 无法务凭据 → 任务 no-op（skipped=true、processed=0、行未被改动），并落审计 `pii.cleanup_skipped`。
- **PII 清理开启后按预期**：置 `PII_CLEANUP_ENABLED=true` + `PII_LEGAL_ACK` → 到期行被去标识化（status=deidentified、buyer_name/phone 清空，processed=1）。

## 6. 可复用脚本（交付物）

| 文件 | 作用 |
|---|---|
| [`scripts/infra/verify_python312.ps1`](../scripts/infra/verify_python312.ps1) | Python 3.12 venv + backend/qa pytest |
| [`scripts/infra/verify_mysql8.ps1`](../scripts/infra/verify_mysql8.ps1) | 真实 MySQL8：迁移/结构/账号分离/audit_logs 篡改必败 |
| [`scripts/infra/verify_redis.ps1`](../scripts/infra/verify_redis.ps1) | 真实 Redis：连接/缓存/锁/多实例/断连恢复 |
| [`scripts/infra/verify_celery_beat.ps1`](../scripts/infra/verify_celery_beat.ps1) | 真实 Celery+Beat：异步/调度/重试/幂等/PII |
| [`scripts/infra/run_all.ps1`](../scripts/infra/run_all.ps1) | 依次全跑并汇总 PASS/FAIL/NOT VERIFIED |
| [`scripts/infra/lib_infra.ps1`](../scripts/infra/lib_infra.ps1) | 公共函数（BITS 下载、端口等待、Python3.12 解析） |
| [`scripts/infra/probes/*.py`](../scripts/infra/probes) | 各验证探针（redis/mysql schema+privilege/pii/celery probe） |
| [`scripts/infra/README.md`](../scripts/infra/README.md) | 使用说明与环境变量 |

运行方式（首次建议逐项跑）：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
pwsh -ExecutionPolicy Bypass -File scripts/infra/verify_python312.ps1
pwsh -ExecutionPolicy Bypass -File scripts/infra/verify_mysql8.ps1 -ReuseInit
pwsh -ExecutionPolicy Bypass -File scripts/infra/verify_redis.ps1
pwsh -ExecutionPolicy Bypass -File scripts/infra/verify_celery_beat.ps1
```

退出码：`0`=PASS，`1`=FAIL，`2`=NOT VERIFIED（无法取得真实服务）。

## 7. 未验证 / 边界（如实声明）

1. **Docker Compose 全链路（`docker-compose.yml` 的 `mysql:8.0` / `redis:7-alpine` 镜像）NOT VERIFIED**：本机无 Docker 引擎/WSL2，无法拉镜像起容器。本报告以**原生真实二进制**等价验证了同等的 MySQL8/Redis 语义；容器编排层（网络、健康检查、镜像构建）未在本机执行。
2. **版本差异**：MySQL 实测 **8.0.37**（官方 Community Server zip，与 `mysql:8.0` 同 8.0 主线）；Redis 实测 **8.12.1**（Windows msys2 构建，非 `redis:7-alpine`）。被测语义（迁移、SETNX/锁、断连、PING 等）在两者上一致；**精确镜像版本一致性属独立事项**。
3. **GitHub Actions 真实 CI（`.github/workflows/infra-integration.yml`）NOT VERIFIED**：需远端 runner 触发，本机无法执行。
4. **Windows POSIX 权限位**：导出文件 0600 的 POSIX 断言在 Windows 上不适用（qa 用例自动 skip，非本任务范围）。
5. **MSVC 运行时依赖**：MySQL zip 不含 `vcruntime140*.dll`/`msvcp140.dll`；本次从本机已存在的 VC++ 运行时（内置 JDK `bin`）复制到 `mysqld.exe` 旁方可启动。**干净主机首次运行可能需安装 “Microsoft Visual C++ 2019 Redistributable”**，否则 `mysqld` 会 `0xC0000135 (DLL not found)`。
6. 会话 stderr 中出现的 `INFO [alembic...]`、`DeprecationWarning: datetime.utcnow()`、`PII cleanup skipped (no-op)` 均为**正常日志**（非失败），相关进程退出码为 0。

## 8. 风险与建议

- 应用代码存在 `datetime.utcnow()` 弃用告警（Python 3.12 下非致命）；建议后续统一为 timezone-aware `datetime.now(datetime.UTC)`（后端事项，不在本次范围）。
- 建议在具备 Docker 的 CI/主机上，用现有 `.github/workflows/infra-integration.yml` 再跑一遍**容器版**链路，以覆盖镜像/编排层（当前为 native 等价验证）。
- MySQL/Redis 账号口令为本报告的一次性本地验证占位值，**禁止用于任何真实环境**。

## 9. 基线与仓库状态

- 任务书所述基线：`HEAD 477d59a（clean）`。
- 本次执行时实际 `git rev-parse HEAD` = **`57ea56d`**（`test(qa): add P2.6-005/BIZ/006 QA matrix + regression (qa 296 passed/2 skipped)`）。任务书所述基线 `477d59a` 之前序并行任务已推进，与任务书基线不同，特此说明。
- 本次改动范围仅新增 `scripts/infra/**` 与本文档 `docs/P2_6_INFRA_ACCEPTANCE.md`；**未修改任何业务代码/迁移/配置**。运行产生的 `backend/celerybeat-schedule.*` 临时件已清理。

## 10. 交付物

- 文档：`docs/P2_6_INFRA_ACCEPTANCE.md`（本文件，含真实命令+真实输出）。
- 脚本：`scripts/infra/**`（4 个 verify 脚本 + run_all + lib + README + probes）。
- 验证方式说明：本机以**真实二进制**（MySQL 8.0.37 / Redis 8.12.1 / Python 3.12.14 / celery 5.4.0）完成，非 mock。
