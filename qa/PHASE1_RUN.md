# Phase 1 统一回归 · 运行记录（真实输出）

> 任务：**P1-QA Phase 1 统一回归与安全验证**　执行：QA & Security Engineer（qa）
> 环境：Windows / PowerShell，Python 3.11.6，pytest 8.3.4。
> 说明：以下为**真实执行**命令与结果；Docker 容器链路因本机 Docker 引擎不可用**未执行**（见 §6）。

---

## 1. 后端测试套件（backend/tests）

```powershell
cd backend
python -m pytest
```
```
39 passed, 3 skipped in 1.31s
```
- 通过：`test_health.py`(6)、`test_models.py`(4)、`test_worker.py`(2)、
  `test_security_hardening.py`(11)、`test_tenant_isolation.py`(10)、`test_audit_approval.py`(6)。
- 跳过：`test_integration_infra.py`(3) —— 需 `CB_RUN_INTEGRATION=1` + 真实 MySQL/Redis/Worker，本机不具备，**如实跳过**。

## 2. QA 统一回归套件（qa/）

```powershell
python -m pytest qa -q
```
```
81 passed in 1.91s
```
按文件（共 81）：
| 文件 | 用例 |
|---|---|
| test_tenant_isolation.py（阶段0） | 5 |
| test_health_contract.py | 7 |
| test_shopee_signature.py | 8 |
| test_oauth_security.py | 4 |
| test_token_leakage.py | 8 |
| test_docker_deploy.py（含 Phase1 增补） | 7 |
| **Phase1 新增**：test_phase1_tenant_auth.py | 11 |
| **Phase1 新增**：test_phase1_security_keys.py | 10 |
| **Phase1 新增**：test_phase1_oauth_policy.py | 9 |
| **Phase1 新增**：test_phase1_audit_approval.py | 6 |
| **Phase1 新增**：test_phase1_token_boundary.py | 6 |

## 3. 平台 OAuth 安全层全量套件（P1-006）

```powershell
python -m pytest platform/crossborder_oauth/tests -q
```
```
26 passed in 0.49s
```

## 4. 平台签名（阶段0 回归）

```powershell
python platform/mock/test_shopee_sign.py     # Ran 11 tests ... OK
python platform/mock/self_test.py            # SELF-TEST PASS: 5/5（MOCK，无网络）
```

## 5. Docker 部署静态校验

```powershell
docker compose -f docker-compose.yml config --quiet    # exit 0
docker compose -f docker-compose.yml config --services  # mysql redis worker backend
```

## 6. 一键运行（qa/run_qa.ps1）

```powershell
& .\qa\run_qa.ps1
```
```
QA RESULT: ALL PASS
```
（依次执行：backend pytest → qa pytest → 平台签名 → 平台 OAuth 26 → docker compose config）

## 7. 未执行（如实，不计为通过）

| 项 | 原因 |
|---|---|
| `docker compose up --build`（MySQL8/Redis/Backend/Worker 真实链路） | 本机 Docker 引擎不可用（P1-002：HypervisorPresent=False，WSL docker-desktop Stopped） |
| 真实 MySQL 8 迁移 + 加密列 at-rest | 同上，仅 SQLite 替身执行过 |
| `RedisCodeConsumptionStore` 真实 Redis 去重 | 无真实 Redis，仅 InMemory 验证 |
| Celery Worker 真实执行 | 无 broker/worker |
| DSH 插件层 system_ping 真实调用 | 由 DSH Agent（P1-007）在隔离 profile 已验证；QA 未重复执行 |
| 真实 Shopee 授权/Token 兑换 | 无 Partner App/授权，仅 Mock |

> 所有 Mock 均带 `_MOCK`/`is_mock` 标识；不得作为「真实联调成功」依据。
