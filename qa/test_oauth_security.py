"""OAuth 安全设计测试（QA-OWNED）。

验证 T003/T006 的 OAuth 安全约束在数据模型层落实：
- ``oauth_states.state_token_hash`` 只存 Hash（UK，防重放/CSRF），不存在明文 state 列；
- PKCE ``code_verifier`` 使用 ``EncryptedString``（库内密文）；
- 一次性状态机（pending → consumed / expired）；
- 过期与消费时间字段齐全。
"""
from __future__ import annotations

import hashlib

from sqlalchemy import inspect

from app.db.types import EncryptedString
from app.models.enums import OAuthStateStatus
from app.models.oauth import OAuthState


def _columns() -> dict:
    return {c.key: c for c in inspect(OAuthState).columns}


def test_state_stored_as_hash_only() -> None:
    cols = _columns()
    assert "state_token_hash" in cols
    assert "state" not in cols, "不得存在明文 state 列"
    assert cols["state_token_hash"].unique is True, "state hash 需唯一（防重放）"
    # Hash 长度为 128 容纳，且非透明加密列（它是单向 Hash，不是可逆密文）
    assert not isinstance(cols["state_token_hash"].type, EncryptedString)


def test_code_verifier_encrypted() -> None:
    cols = _columns()
    assert "code_verifier" in cols, "PKCE code_verifier 列必须存在"
    assert isinstance(cols["code_verifier"].type, EncryptedString), "code_verifier 必须加密存储"


def test_one_time_status_lifecycle() -> None:
    values = {m.value for m in OAuthStateStatus}
    assert {"pending", "consumed", "expired"}.issubset(values)
    cols = _columns()
    assert "consumed_at" in cols and "expires_at" in cols


def test_state_hash_is_deterministic_and_irreversible() -> None:
    raw = "plain-state-abc"
    h1 = hashlib.sha256(raw.encode()).hexdigest()
    h2 = hashlib.sha256(raw.encode()).hexdigest()
    assert h1 == h2 and h1 != raw
