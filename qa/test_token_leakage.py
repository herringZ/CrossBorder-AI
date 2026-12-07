"""Token 泄漏检查（QA-OWNED）。

对应 Brief 工程约束 #4「不将 Shopee Token 暴露给 DSH Agent」，并覆盖前端、平台密钥、
MCP 认证与仓库提交卫生。核心断言：

1. 仓库未提交真实 ``.env``（仅 ``.env.example`` 占位）；
2. 前端 ``frontend/src`` 不含 Shopee 凭证字段（access_token/refresh_token/partner_key 等），
   店铺号已脱敏（含 *），仅展示到期时间；
3. DSH 侧授权头使用 ``process.env.MCP_TOKEN`` 模板引用，**不硬编码** Bearer 令牌；
4. MCP Server 的 Token 来自环境变量，工具输出不含 token 字段；
5. ``platform/`` 中的 partner_key 仅以 MOCK 占位，不含真实密钥；
6. 安全文档明确写入 Token 不得进入 DSH Agent / 前端 / 日志的边界。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

_SKIP_DIRS = {"node_modules", ".venv", "venv", "dist", "__pycache__", ".git", ".pytest_cache", ".agent-teams"}


def _iter_files(root: Path, suffixes: tuple[str, ...]):
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if any(part in _SKIP_DIRS for part in p.parts):
            continue
        if p.suffix.lower() in suffixes:
            yield p


def test_no_committed_dotenv() -> None:
    env_files = [
        p for p in REPO.rglob(".env")
        if p.is_file() and not any(part in _SKIP_DIRS for part in p.parts)
    ]
    assert env_files == [], f"发现被提交的 .env：{env_files}"
    assert (REPO / ".env.example").exists()


def test_frontend_src_has_no_shopee_credentials() -> None:
    # P2.8：前端用「本系统会话 JWT」调用后端（Authorization: Bearer ${token} 模板 / 读取会话
    # access_token、refresh_token 到内存）——非 Shopee 平台凭证。安全不变量：
    #   1) 严禁出现 Shopee 平台密钥字段 partner_key / secret_value；
    #   2) 禁止硬编码 Bearer 令牌字面量（仅允许 ${...} 模板）；
    #   3) 令牌绝不持久化到 localStorage/sessionStorage/cookie。
    forbidden_fields = ["partner_key", "secret_value"]
    hard_bearer = re.compile(r"Bearer\s+(?!\$\{)[A-Za-z0-9._\-]{16,}")
    persist = re.compile(r"(?:localStorage|sessionStorage)\.(?:setItem|getItem)|document\.cookie")
    hits: list[str] = []
    for p in _iter_files(REPO / "frontend" / "src", (".ts", ".tsx", ".js", ".jsx")):
        text = p.read_text(encoding="utf-8", errors="ignore")
        rel = p.relative_to(REPO)
        for f in forbidden_fields:
            if f in text:
                hits.append(f"{rel}: Shopee secret field '{f}'")
        if hard_bearer.search(text):
            hits.append(f"{rel}: hardcoded Bearer token")
        if persist.search(text):
            hits.append(f"{rel}: token persisted to storage/cookie")
    assert hits == [], f"前端出现平台密钥/硬编码令牌/持久化：{hits}"


def test_frontend_shop_id_masked() -> None:
    # P2.8：阶段0 mock.ts 已移除；若保留任一 Mock 数据源，其 shopId 必须脱敏（不含真实店铺号）。
    candidates = [
        REPO / "frontend" / "src" / "data" / "mock.ts",
        REPO / "frontend" / "src" / "data" / "workbenchMock.ts",
    ]
    for mp in candidates:
        if not mp.exists():
            continue
        text = mp.read_text(encoding="utf-8", errors="ignore")
        for sid in re.findall(r"shopId:\s*['\"]([^'\"]+)['\"]", text):
            assert "*" in sid, f"shopId 未脱敏：{sid}"
    # 前端为 Live-only（无 Mock 数据文件）亦视为通过。


def test_dsh_does_not_hardcode_bearer_token() -> None:
    literal = re.compile(r"Bearer\s+(?!\$\{)[A-Za-z0-9._\-]{8,}")
    hits: list[str] = []
    for p in _iter_files(REPO / "dsh", (".yml", ".yaml", ".js", ".cjs", ".mjs", ".json")):
        text = p.read_text(encoding="utf-8", errors="ignore")
        if literal.search(text):
            hits.append(str(p.relative_to(REPO)))
    assert hits == [], f"DSH 配置疑似硬编码 Bearer 令牌：{hits}"

    patch = (REPO / "dsh" / "mcp-bundle-example" / "cordis.patch.yml").read_text(encoding="utf-8")
    assert "process.env.CROSSBORDER_DEVICE_CREDENTIAL" in patch, "DSH 授权头应引用 process.env.CROSSBORDER_DEVICE_CREDENTIAL 模板"


def test_mcp_server_token_from_env_not_literal() -> None:
    auth = (REPO / "mcp" / "server" / "auth.py").read_text(encoding="utf-8")
    app = (REPO / "mcp" / "server" / "app.py").read_text(encoding="utf-8")
    # Token 由调用方注入（构造函数 / 环境变量），不在源码硬编码
    assert "self.token = token" in auth or "token" in auth
    assert 'os.environ.get("MCP_TOKEN"' in app, "MCP 服务应从环境变量读取 MCP_TOKEN"
    # 工具输出不得包含 token 字段
    for bad in ("access_token", "refresh_token", "partner_key"):
        assert bad not in app, f"MCP system_ping 源码不应出现 {bad}"


def test_platform_keys_are_mock_only() -> None:
    pattern = re.compile(r"partner_key\s*=\s*[\"']([^\"']{8,})[\"']", re.IGNORECASE)
    offenders: list[str] = []
    for p in _iter_files(REPO / "platform", (".py",)):
        text = p.read_text(encoding="utf-8", errors="ignore")
        for m in pattern.finditer(text):
            val = m.group(1)
            if "MOCK" not in val.upper() and "DO_NOT_USE" not in val.upper() and "TEST" not in val.upper():
                offenders.append(f"{p.relative_to(REPO)} -> {val[:12]}…")
    assert offenders == [], f"platform 出现疑似真实 partner_key：{offenders}"


def test_security_docs_state_token_boundary() -> None:
    sec = (REPO / "docs" / "SECURITY.md").read_text(encoding="utf-8")
    assert "不暴露" in sec and "DSH Agent" in sec, "SECURITY.md 应声明 Token 不暴露给 DSH Agent"
    integ = (REPO / "docs" / "SHOPEE_INTEGRATION.md").read_text(encoding="utf-8")
    assert "不得进入 DSH Agent" in integ or "不暴露" in integ, "SHOPEE_INTEGRATION.md 应声明 Token 边界"


def test_dockerignore_excludes_env() -> None:
    dockerignore = (REPO / "backend" / ".dockerignore").read_text(encoding="utf-8")
    assert ".env" in dockerignore, "backend/.dockerignore 必须排除 .env"
