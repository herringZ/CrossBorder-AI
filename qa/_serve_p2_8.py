"""P2.8-07 E2E — 真实后端进程（uvicorn）启动器。

用**真实 FastAPI app**（``app.main:app``，真实路由/Service/SEC-1/审计）在 127.0.0.1 上
以 uvicorn 启动，配：
  * 内存 SQLite（``Base.metadata.create_all``）+ 共享种子（``qa/_p2_8_seed.py``）。
  * 注入 ``MockShopeeClient``（无真实 Shopee 网络）。
  * 必要的安全环境变量（JWT/加密/pepper/OAuth 回调白名单等）。

用途：``qa/p2_8_e2e_demo.py`` 通过**真实 HTTP** 驱动场景 A/B/C/D/E/F（进程级 E2E）。
真实 MySQL8 / Redis / Celery Worker / Shopee = NOT VERIFIED（SQLite + Mock）。

运行（Python 3.12，仓库根目录）：
    .venv312\\Scripts\\python.exe qa\\_serve_p2_8.py --port 8911 --secret <jwt>
"""
from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
BACKEND = os.path.join(REPO, "backend")
PLATFORM = os.path.join(REPO, "platform")


def _bootstrap_env(secret: str) -> None:
    os.environ.setdefault("AUTH_JWT_SECRET", secret)
    os.environ.setdefault("AUTH_JWT_ALGORITHM", "HS256")
    os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", "p28-qa-demo-enc-key")
    os.environ.setdefault("LICENSE_CODE_PEPPER", "p28-qa-demo-license-pepper")
    os.environ.setdefault("PAIRING_CODE_PEPPER", "p28-qa-demo-pairing-pepper")
    os.environ.setdefault("DEVICE_CREDENTIAL_PEPPER", "p28-qa-demo-device-pepper")
    os.environ.setdefault("REGISTRATION_MODE", "open")
    os.environ.setdefault("AUTH_RATE_LIMIT_BACKEND", "memory")
    os.environ.setdefault("AUTH_RATE_LIMIT_PER_WINDOW", "100000")
    os.environ.setdefault("SHOPEE_PARTNER_ID", "600001")
    os.environ.setdefault("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_P28_QA_NOT_REAL")
    os.environ.setdefault("PLATFORM_OAUTH_ALLOWED_REDIRECT_URIS", "http://127.0.0.1:9999/callback")
    os.environ.setdefault("PLATFORM_OAUTH_REQUIRE_HTTPS", "true")
    os.environ.setdefault("APP_ENV", "development")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8911)
    parser.add_argument("--secret", default="p28-qa-demo-jwt-secret")
    args = parser.parse_args()

    for p in (BACKEND, PLATFORM, HERE):
        if p not in sys.path:
            sys.path.insert(0, p)

    _bootstrap_env(args.secret)

    import app.models  # noqa: F401  注册所有表
    from sqlalchemy import BigInteger, create_engine, event, inspect
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    # SQLite 下为 BigInteger 主键分配 id（MySQL8 由数据库自增；仅本地演示用）。
    _seq = {"v": 100000}

    @event.listens_for(Session, "before_flush")
    def _assign_bigint_pks(session, flush_context, instances):  # noqa: ANN001
        for obj in list(session.new):
            mapper = inspect(obj).mapper
            pk = mapper.primary_key[0]
            if isinstance(pk.type, BigInteger) and getattr(obj, pk.key, None) is None:
                _seq["v"] += 1
                setattr(obj, pk.key, _seq["v"])

    from app.adapters.platforms.shopee.registry import CapabilityRegistry
    from app.api.biz_deps import get_capability_registry, get_shopee_client
    from app.db.base import Base
    from app.db.session import get_db
    from app.main import app
    from _p2_8_seed import build_mock, seed_core

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    seed_core(engine)
    mock = build_mock()

    def _override_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_shopee_client] = lambda: mock
    app.dependency_overrides[get_capability_registry] = lambda: CapabilityRegistry()

    print(f"SERVE_READY port={args.port}", flush=True)
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
