# qa/ — 阶段 0 质量保障测试套件（T008）

QA & Security Engineer 维护的**可运行**测试样例，覆盖阶段 0 关键契约。策略与审查见
[`docs/QA_STRATEGY.md`](../docs/QA_STRATEGY.md)。

## 用例与覆盖

| 文件 | 覆盖 |
|---|---|
| `test_tenant_isolation.py` | 多租户隔离：Repository 按 org 过滤；**跨租户越权 → HTTP 403**（含参考 FastAPI 接线） |
| `test_health_contract.py` | `/health/live` 200、`/health` 三依赖任一 down→503、异常降级 |
| `test_shopee_signature.py` | Shopee v2 签名：官方 base string、HMAC 向量、敏感度（纯本地） |
| `test_oauth_security.py` | OAuthState：state 只存 Hash、PKCE 加密、一次性生命周期 |
| `test_token_leakage.py` | Token 泄漏扫描：前端/DSH/MCP/仓库卫生 + **DSH Agent 不得见 Token** 边界 |
| `test_docker_deploy.py` | Docker 部署：compose 服务/健康检查/Dockerfile 非 root/`compose config` 校验 |

## 前提

```powershell
python -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r backend/requirements-dev.txt
```

## 运行

```powershell
# 全部 QA 用例
python -m pytest qa -v

# 一键：后端套件 + QA 套件 + 平台签名 + Docker 静态校验
pwsh -File qa\run_qa.ps1
```

## 说明（真实边界）

- 本套件**不依赖**真实 MySQL/Redis/Worker；真实中间件联调见 `backend/tests/test_integration_infra.py`（需 `CB_RUN_INTEGRATION=1`）。
- `docker compose up --build` 容器链路需可用 Docker daemon，本阶段未执行；`docker compose config` 仅做静态校验。
- 所有 MOCK 数据/密钥仅用于本地验证，**不代表已与 Shopee 真实联调**。
