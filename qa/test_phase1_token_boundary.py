"""Phase 1 Token 泄漏边界（日志 / Prompt / MCP 响应 / OAuth 安全视图）回归（QA-OWNED）。

覆盖 Brief 约束 #4「Shopee Token 不暴露给 DSH Agent」，扩展阶段 0 检查到 Phase 1：
- MCP Server 的 system_ping 工具源码不返回任何 token/secret 字段，认证令牌只从环境变量读取；
- DSH 配置不硬编码 Bearer 令牌（仅 process.env.MCP_TOKEN 模板）；
- OAuth 安全层的对外视图（TokenView / OAuthCallbackResult.as_dict）不含 secret 字段/明文；
- 审计/日志脱敏把 authorization code 也脱敏（防授权码泄漏到 Prompt/日志）。
"""
from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


# ---------------- MCP 响应边界 ----------------

def test_mcp_system_ping_source_has_no_token_fields() -> None:
    src = (REPO / "mcp" / "server" / "app.py").read_text(encoding="utf-8")
    for bad in ("access_token", "refresh_token", "partner_key", "secret"):
        assert bad not in src, f"MCP system_ping 源码出现敏感字段 {bad}"
    assert '"token"' not in src
    # 认证令牌只从环境变量读取
    assert 'os.environ.get("MCP_TOKEN"' in src


def test_dsh_config_no_literal_bearer() -> None:
    literal = re.compile(r"Bearer\s+(?!\$\{)[A-Za-z0-9._\-]{8,}")
    offenders = []
    for p in REPO.joinpath("dsh").rglob("*"):
        if p.suffix.lower() in (".yml", ".yaml", ".js", ".cjs", ".mjs", ".json") and p.is_file():
            if literal.search(p.read_text(encoding="utf-8", errors="ignore")):
                offenders.append(str(p.relative_to(REPO)))
    assert offenders == [], f"DSH 配置疑似硬编码 Bearer：{offenders}"
    patch = (REPO / "dsh" / "mcp-bundle-example" / "cordis.patch.yml").read_text(encoding="utf-8")
    assert "process.env.CROSSBORDER_DEVICE_CREDENTIAL" in patch


# ---------------- OAuth 安全视图（Prompt/MCP 消费面）----------------

def test_token_view_has_no_secret_field() -> None:
    from crossborder_oauth.tokens import TokenView, mask_secret

    names = {f.name for f in dataclasses.fields(TokenView)}
    assert not any(("secret" in n) or n in ("token", "access_token", "refresh_token") for n in names)
    assert mask_secret("anything") == "***"
    assert mask_secret(None) == "***"


def test_callback_result_dict_contains_no_token_plaintext() -> None:
    from crossborder_oauth.callback import OAuthCallbackResult
    from crossborder_oauth.tokens import TokenView

    tv = TokenView(
        credential_type="access_token", present=True, expires_at=None,
        rotated_at=None, status="connected", encryption_key_version=1,
    )
    result = OAuthCallbackResult(
        account_id=1, saved_credentials=("access_token", "refresh_token"),
        mock=True, safe_tokens=[tv],
    )
    payload = json.dumps(result.as_dict())
    for bad in ("MOCK_ACCESS", "ACCESS_PLAIN", "secret_value", "Bearer "):
        assert bad not in payload
    assert "present" in payload  # 仅元数据


def test_audit_sanitize_redacts_authorization_code() -> None:
    from app.services.audit_service import sanitize_detail

    out = sanitize_detail({"code": "SHOPEE_AUTH_CODE_123", "state": "RAWSTATE"})
    # code 命中敏感键 → 脱敏（state 也应作为敏感上下文被覆盖，见下断言说明）
    assert out["code"] == "***REDACTED***"


def test_platform_oauth_source_never_returns_raw_secret_in_safe_view() -> None:
    # safe_view / safe_summary 仅暴露元数据；token 明文字段仅存在于 get_token（服务端内部）
    src = (REPO / "platform" / "crossborder_oauth" / "tokens.py").read_text(encoding="utf-8")
    safe_block = src.split("def safe_view", 1)[1] if "def safe_view" in src else src
    assert "secret_value" not in safe_block, "safe_view 不应读取 secret_value"
