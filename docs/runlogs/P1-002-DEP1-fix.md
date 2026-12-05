# P1-FIX-01 · 修复 DEP-1：compose 显式注入必需密钥（fail-closed）

> 来源：QA(P1-QA) 部署 Blocker **DEP-1**。
> 修复时间：2026-12-05。执行：Backend。仅改 docker-compose.yml / .env.example / backend/README（无业务代码、无新依赖）。

## 1. 问题
`docker-compose.yml` 的 `backend` 与 `worker` 仅通过 `env_file: .env (required:false)` 提供环境变量，
未显式注入 `CREDENTIAL_ENCRYPTION_KEY` / `LICENSE_CODE_PEPPER` / `AUTH_JWT_SECRET`。
在 P1-004 的启动 fail-closed 下，缺 `.env` 时容器启动后进程崩溃，但 `docker compose config/up` 不报错，
问题被推迟到运行时暴露。

## 2. 修复
在 `backend` 与 `worker` 的 `environment` 中显式注入三把必需密钥，使用 `${VAR:?...}` 语法，
使缺失时在 **compose 编排层**即 fail-closed：

```yaml
      CREDENTIAL_ENCRYPTION_KEY: "${CREDENTIAL_ENCRYPTION_KEY:?CREDENTIAL_ENCRYPTION_KEY is required; set it in .env}"
      LICENSE_CODE_PEPPER: "${LICENSE_CODE_PEPPER:?LICENSE_CODE_PEPPER is required; set it in .env}"
      AUTH_JWT_SECRET: "${AUTH_JWT_SECRET:?AUTH_JWT_SECRET is required; set it in .env}"
```

- 保留 `env_file: .env (required:false)` 供其它可选变量。
- `.env.example` 已含三变量占位（`change-me-*`，dev 可跑；生产须真实值）。
- `backend/README.md` 增补「必需密钥（fail-closed · DEP-1 修复）」说明与校验命令。

## 3. 验证（无需 Docker daemon，仅 `docker compose config`）

前置：仓库根无 `.env` 文件（`dotenv_exists=False`），排除 compose 自动加载 `.env` 的干扰。

### CASE A — 未设置三变量（期望：非零 + 提示缺失）
```
EXIT=1
docker : error while interpolating services.backend.environment.LICENSE_CODE_PEPPER:
required variable LICENSE_CODE_PEPPER is missing a value: LICENSE_CODE_PEPPER is required; set it in .env
```

### CASE B — 设置三变量（期望：exit 0）
```
EXIT=0
```
命令：`$env:CREDENTIAL_ENCRYPTION_KEY=...; $env:LICENSE_CODE_PEPPER=...; $env:AUTH_JWT_SECRET=...; docker compose config --quiet`

### CASE C — 仅缺其中一项（期望：非零 + 指名缺失项）
```
EXIT=1
docker : error while interpolating services.backend.environment.LICENSE_CODE_PEPPER:
required variable LICENSE_CODE_PEPPER is missing a value: LICENSE_CODE_PEPPER is required; set it in .env
```

### 服务定义校验（设置三变量后）
`docker compose config --services` → `mysql / redis / backend / worker`（4 服务解析正常）。

## 4. 结论
- DEP-1 已修复：缺密钥时 `docker compose config/up` **直接失败**（exit 非零并提示缺失变量），
  不再出现“容器启动后才崩溃且 compose 不报错”。
- 本机无 Docker daemon，`docker compose up` 的真实容器启动仍无法在本机验证（环境限制见
  `P1-002-summary.md`）；本修复的 config 层验证已真实执行并通过。
- 复现：在具备 Docker 的机器上 `Copy-Item .env.example .env` 填真实值 → `docker compose config --quiet`（应 exit0）
  → `docker compose up --build -d` → `curl /health`（期望三项 ok）。
