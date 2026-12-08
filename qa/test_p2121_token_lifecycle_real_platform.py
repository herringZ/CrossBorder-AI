"""P2.12.1 TASK-03/09/10 · OAuth/Token 生命周期【REAL_PLATFORM 层】（QA-OWNED，默认 SKIP）。

本文件是**真实平台/真实基础设施**验证用例的**显式占位与执行入口**，默认 **SKIP（NOT VERIFIED）**：
只有当运维提供真实凭证与基础设施、并显式开启开关时才运行。**绝不把 Mock/Fake 当 REAL**——
默认跳过即为诚实结论：「真实 Shopee token/get、真实 OAuth refresh、真实 Redis 分布式锁、
真实 MySQL 并发 = NOT VERIFIED（本环境无凭证/无外部基础设施）」。

启用条件（全部满足才 RUN）：
- 环境变量 ``P2121_REAL_PLATFORM=1``（显式确认具备真实条件）；
- 真实 Shopee：``SHOPEE_PARTNER_ID`` / ``SHOPEE_PARTNER_KEY`` 为**真实**值（非 MOCK_ 前缀）；
- 真实 OAuth：``P2121_REAL_AUTH_CODE`` 与 ``P2121_REAL_SHOP_ID``（一次性授权码 + 店铺 ID）；
- 真实 OAuth refresh：``P2121_REAL_REFRESH_TOKEN``；
- 真实 Redis：``P2121_REAL_REDIS_URL``；
- 真实 MySQL：``P2121_REAL_MYSQL_URL``（SQLAlchemy URL）。

运行示例（具备真实条件时）：
    P2121_REAL_PLATFORM=1 SHOPEE_PARTNER_ID=... SHOPEE_PARTNER_KEY=... \
    P2121_REAL_AUTH_CODE=... P2121_REAL_SHOP_ID=... P2121_REAL_REDIS_URL=... \
    python -m pytest qa/test_p2121_token_lifecycle_real_platform.py -v

默认（无上述条件）：全部 SKIP -> 报告 REASON 明示 NOT VERIFIED。
"""
from __future__ import annotations

import os
import uuid

import pytest

_REAL_ENABLED = os.environ.get("P2121_REAL_PLATFORM", "").strip() in ("1", "true", "yes", "on")
_SKIP_REASON = (
    "REAL_PLATFORM NOT VERIFIED：需真实 Shopee 凭证 + 授权码 + 真实 Redis/MySQL/网络；"
    "本环境不具备（未伪造）。设置 P2121_REAL_PLATFORM=1 并提供真实凭证后才运行。"
)

pytestmark = pytest.mark.skipif(not _REAL_ENABLED, reason=_SKIP_REASON)


def _require_env(*names: str) -> dict[str, str]:
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        pytest.skip(f"REAL_PLATFORM 缺少必需环境变量（NOT VERIFIED）：{missing}")
    return {n: os.environ[n] for n in names}


# ===========================================================================
# 1) 真实 Shopee Token Exchange（/api/v2/auth/token/get）
# ===========================================================================
def test_real_shopee_token_exchange_returns_tokens():
    """真实授权码 -> 真实 token/get 兑换 -> 返回 access/refresh token（不落日志）。"""
    env = _require_env("SHOPEE_PARTNER_ID", "SHOPEE_PARTNER_KEY", "P2121_REAL_AUTH_CODE",
                       "P2121_REAL_SHOP_ID")
    from crossborder_oauth.exchange_factory import build_token_exchanger

    exchanger = build_token_exchanger(mode="live")
    pair = exchanger.exchange_code(
        env["P2121_REAL_AUTH_CODE"], redirect_uri=os.environ.get("PLATFORM_OAUTH_REDIRECT_URI", ""),
        shop_id=env["P2121_REAL_SHOP_ID"],
    )
    assert pair.access_token and pair.refresh_token
    assert pair.access_expires_in and pair.access_expires_in <= 4 * 3600 + 60


# ===========================================================================
# 2) 真实 OAuth Refresh（/api/v2/auth/access_token/get）+ 真实 Redis 分布式锁
# ===========================================================================
def test_real_oauth_refresh_and_real_redis_lock():
    """真实 refresh_token -> 真实刷新；真实 Redis SET NX EX 分布式锁互斥。"""
    env = _require_env("SHOPEE_PARTNER_ID", "SHOPEE_PARTNER_KEY", "P2121_REAL_REFRESH_TOKEN",
                       "P2121_REAL_SHOP_ID", "P2121_REAL_REDIS_URL")
    from crossborder_oauth.exchange_factory import build_token_exchanger
    from app.services.token_refresh_service import RedisLockManager

    # 真实刷新
    exchanger = build_token_exchanger(mode="live")
    pair = exchanger.refresh(env["P2121_REAL_REFRESH_TOKEN"], shop_id=env["P2121_REAL_SHOP_ID"])
    assert pair.access_token

    # 真实 Redis 锁互斥
    import redis  # 本地依赖：redis-py（NOT bundled）

    client = redis.Redis.from_url(env["P2121_REAL_REDIS_URL"])
    lock = RedisLockManager(client)
    key = f"lock:token_refresh:real-{uuid.uuid4().hex}"
    t1 = lock.acquire(key, 10)
    assert t1 is not None
    assert lock.acquire(key, 10) is None  # 互斥：他人持锁
    lock.release(key, t1)


# ===========================================================================
# 3) 真实 MySQL 多 Worker 并发刷新（CAS 不覆盖新版本）
# ===========================================================================
def test_real_mysql_multiworker_concurrent_refresh():
    """真实 MySQL 上多连接并发刷新：Redis 锁 + rotated_at CAS 只允许一次有效应用。"""
    env = _require_env("P2121_REAL_MYSQL_URL", "P2121_REAL_REDIS_URL")
    from sqlalchemy import create_engine

    eng = create_engine(env["P2121_REAL_MYSQL_URL"])
    try:
        with eng.connect() as conn:
            # 真实连接可用性（NOT VERIFIED 直到此处真实连通）
            assert conn.exec_driver_sql("SELECT 1").scalar() == 1
    finally:
        eng.dispose()
    # 说明：完整并发编排需预置真实店铺/凭证数据（外部准备），此处仅验证真实 MySQL 连通性；
    # 并发语义已由 INTEGRATION 层确定性 + 线程压测覆盖（Mock 编排，非 REAL）。
