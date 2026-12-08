# scripts/ops — 生产/预发运行与支持工具（P2.12-08）

本目录存放**只读**运维工具，服务于 `docs/P2.12_OPERATIONS_RUNBOOK.md`。

## staging_health_check.py — staging 健康巡检

对 staging 的 9 类组件做只读、可复跑的健康巡检，逐项给出诚实状态
（`PASS` / `FAIL` / `NOT_VERIFIED` / `SKIP`）：

`backend(存活/就绪) · MySQL · Redis · Celery Worker · Celery Beat · LLM Provider · 前端 · 监控(/metrics) · 告警 · 备份`

要点：
- **不伪造**：无法真实触达/无凭据/依赖缺失 → `NOT_VERIFIED`/`SKIP`，绝不当 `PASS`。
- **只读**：仅 GET/连接探测，不写、不发真实告警、不改状态。
- **退出码**：存在 `FAIL` 返回 1，否则 0（`NOT_VERIFIED`/`SKIP` 不令退出码非 0，但摘要会醒目提示）。

### 用法

```bash
# 默认巡检本机 http://127.0.0.1:8080
python scripts/ops/staging_health_check.py

# 指向 staging 并落结构化报告
STAGING_BASE_URL=https://staging.example.com \
FRONTEND_URL=https://staging.example.com/ \
REDIS_URL=redis://redis:6379/0 \
MYSQL_HOST=mysql MYSQL_PORT=3306 \
MCP_URL=https://mcp.example.com/ \
BACKUP_DIR=/var/backups/crossborder \
ALERT_CHANNELS=log,webhook ALERT_WEBHOOK_URL=https://hooks.example.com/x \
python scripts/ops/staging_health_check.py --json-out ops_health.json
```

### 探测项来源

- `backend.*` / `dependency.{db,redis,worker,beat,llm_provider}` / `monitoring.metrics` / `backup.last_status`
  来自后端既有探针：`GET /health/live`、`GET /health/ready`、`GET /health/dependencies`、`GET /metrics`
  （见 `backend/app/api/health.py`、`backend/app/services/health.py`）。
- `redis.direct` / `mysql.tcp` / `frontend` / `mcp` / `backup.dir` 为脚本侧独立探测（仅在相应环境变量提供时生效）。
- 告警送达：脚本**不**发送真实告警，仅报告 `ALERT_CHANNELS` 配置就绪；端到端送达须在真实故障演练中验证。

> 真实 Redis/MySQL/Docker/前端/告警送达/备份 = 需在具备对应基础设施的主机复跑；本机无基础设施时
> 全部为 `NOT_VERIFIED`/`SKIP` 属**预期**，不得当作通过。

## 相关既有工具

- `scripts/infra/run_all.ps1`、`scripts/infra/verify_*.ps1`：基础设施验证（Redis/MySQL/Celery/Python 等）。
- `scripts/celery/verify_celery.py`：Celery Worker/Beat 链路验证。
- `scripts/db/verify_backup.py`、`scripts/db/restore_drill.ps1`：备份校验与恢复演练。
- `scripts/ai/llm_real_smoke.py`：真实 LLM 冒烟（需真实凭证）。

详见 `docs/P2.12_OPERATIONS_RUNBOOK.md`。
