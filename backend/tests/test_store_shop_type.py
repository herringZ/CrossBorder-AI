"""P2.6-002-01 Store 模型与迁移 0006 测试。

覆盖：
- Store 新增 shop_type / merchant_id 列与索引、默认 UNKNOWN、唯一约束保持；
- ORM 默认 shop_type=UNKNOWN、merchant_id=None；
- Alembic 0006 迁移数据兼容：已有行升级后 shop_type=unknown、其余字段不变；downgrade -1 删列且数据保留。
使用 SQLite 替身真实执行 Alembic（非生产 MySQL）。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.models  # noqa: F401
from app.db.base import Base
from app.models.enums import Platform, ShopType, StoreStatus
from app.models.store import Store

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def test_store_columns_metadata() -> None:
    table = Base.metadata.tables["stores"]
    assert "shop_type" in table.columns
    assert "merchant_id" in table.columns

    shop_type = table.columns["shop_type"]
    assert shop_type.nullable is False
    assert str(shop_type.server_default.arg) == "unknown"

    merchant_id = table.columns["merchant_id"]
    assert merchant_id.nullable is True

    index_names = {idx.name for idx in table.indexes}
    assert "ix_stores_shop_type" in index_names
    assert "ix_stores_merchant_id" in index_names

    # 租户唯一约束保持
    uqs = {c.name for c in table.constraints if c.__class__.__name__ == "UniqueConstraint"}
    assert "uq_stores_org_platform_external" in uqs


def test_orm_default_shop_type_unknown() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        store = Store(
            id=1,
            organization_id=1,
            platform=Platform.SHOPEE,
            name="Store",
            external_store_id="s-1",
            status=StoreStatus.ACTIVE,
        )
        s.add(store)
        s.commit()
        s.refresh(store)
        assert store.shop_type == ShopType.UNKNOWN
        assert store.merchant_id is None
    engine.dispose()


def _alembic_config(db_url: str) -> Config:
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    return cfg


def test_migration_0006_data_compatibility(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = (tmp_path / "mig.db").as_posix()
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    from app.core.config import get_settings

    get_settings.cache_clear()
    cfg = _alembic_config(db_url)

    # 1) 建到 0005（无 shop_type/merchant_id），插入一条“已有行”
    command.upgrade(cfg, "0005_buyer_pii")
    con = sqlite3.connect(db_file)
    try:
        con.execute(
            "INSERT INTO stores (id, organization_id, platform, name, external_store_id, region, status) "
            "VALUES (1, 1, 'shopee', 'Legacy Store', 'legacy-1', 'TW', 'active')"
        )
        con.commit()
    finally:
        con.close()

    # 2) upgrade head -> 0006：已有行 shop_type=unknown、merchant_id NULL、其余不变
    command.upgrade(cfg, "head")
    con = sqlite3.connect(db_file)
    try:
        row = con.execute(
            "SELECT name, external_store_id, region, shop_type, merchant_id FROM stores WHERE id=1"
        ).fetchone()
        assert row is not None
        name, ext, region, shop_type, merchant_id = row
        assert (name, ext, region) == ("Legacy Store", "legacy-1", "TW")
        assert shop_type == "unknown"           # 禁止猜测真实类型
        assert merchant_id is None
    finally:
        con.close()

    # 3) downgrade -1 -> 0005：删列且数据保留
    command.downgrade(cfg, "0005_buyer_pii")
    con = sqlite3.connect(db_file)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(stores)")]
        assert "shop_type" not in cols and "merchant_id" not in cols
        row2 = con.execute("SELECT name FROM stores WHERE id=1").fetchone()
        assert row2 == ("Legacy Store",)
    finally:
        con.close()

    get_settings.cache_clear()
