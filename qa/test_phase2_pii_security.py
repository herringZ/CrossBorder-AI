"""Phase 2 · 台湾站 PII 安全测试矩阵（QA-OWNED，可运行子集）。

配套 docs/QA_STRATEGY_PHASE2.md 的矩阵，对 P2-002 的 PII 安全实现做**独立**回归
（内存 SQLite + 合成数据，无 MySQL/Redis/网络）。覆盖矩阵维度：
- 加密落库（库内密文）/ ORM 明文；覆盖 Local Shop 与 Cross Border Shop 两类店铺（存储层同表同加密路径）；
- 默认脱敏（默认 masked=True，P2-FIX-01 已修复）+ 掩码函数；明文路径需 owner/admin + purpose + 审计；
- >90 天清理/去标识化（旧清理、新保留；purge 模式）；**生产门控**：默认禁用，需 `PII_CLEANUP_ENABLED=true` + `PII_LEGAL_ACK` 才执行，否则 no-op+审计；
- PII 访问控制（跨租户）与审计；导出/删除（数据主体权利）；
- 禁止持久化含 PII 的物流标签（列名巡检）；
- Celery Beat 注册、90 天到期计算。

说明：接口层（HTTP）与真实 Shopee Sandbox 双店铺类型差异**待联调**，本文件不含网络用例。
"""
from __future__ import annotations

import inspect
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.models.audit import AuditLog
from app.models.enums import PIIStatus, Platform, StoreStatus
from app.models.organization import Organization
from app.models.pii import OrderBuyerPII
from app.models.store import Store
from app.models.user import User
from app.security.tenant import TenantAccessError, TenantContext
from app.services.pii_service import (
    PiiRetentionService,
    PiiService,
    build_retention_expire_at,
    forbidden_label_columns,
    mask_address,
    mask_name,
    mask_phone,
)

ORG_A, ORG_B = 1, 2
STORE_LOCAL, STORE_CROSSBORDER = 101, 201
NAME, PHONE, ADDR = "王小明", "0912-345-678", "台北市信義區某路 123 號 5 樓"


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p2qa-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2qa-pepper")
    monkeypatch.setenv("AUTH_JWT_SECRET", "p2qa-jwt")
    get_settings.cache_clear()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="tw-a"),
                Organization(id=ORG_B, name="Org B", slug="tw-b"),
                User(id=7, email="pii@example.com"),
                Store(id=STORE_LOCAL, organization_id=ORG_A, platform=Platform.SHOPEE,
                      name="TW Local Shop", external_store_id="tw-local", region="TW", status=StoreStatus.ACTIVE),
                Store(id=STORE_CROSSBORDER, organization_id=ORG_A, platform=Platform.SHOPEE,
                      name="TW Cross Border Shop", external_store_id="tw-cb", region="TW", status=StoreStatus.ACTIVE),
            ]
        )
        s.commit()
    yield eng
    eng.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def cleanup_gate_on(monkeypatch: pytest.MonkeyPatch):
    """显式开启 PII 清理生产门控（P2-FIX-05）：PII_CLEANUP_ENABLED=true + PII_LEGAL_ACK 非空。"""
    monkeypatch.setenv("PII_CLEANUP_ENABLED", "true")
    monkeypatch.setenv("PII_LEGAL_ACK", "QA-LEGAL-ACK: synthetic test only")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _ctx(org: int = ORG_A) -> TenantContext:
    return TenantContext(organization_id=org, user_id=7, role="operator")


def _add(s: Session, store: int, order: str, *, org: int = ORG_A, days_ago: int = 1) -> OrderBuyerPII:
    collected = datetime.utcnow() - timedelta(days=days_ago)
    row = OrderBuyerPII(
        organization_id=org, store_id=store, external_order_id=order, region="TW",
        buyer_name=NAME, buyer_phone=PHONE, buyer_address=ADDR,
        collected_at=collected, retention_expire_at=collected + timedelta(days=90),
    )
    s.add(row)
    s.flush()
    return row


# ---------------- 加密落库（双店铺类型）----------------

@pytest.mark.parametrize("store", [STORE_LOCAL, STORE_CROSSBORDER])
def test_pii_encrypted_at_rest_for_both_shop_types(engine, store: int) -> None:
    with Session(engine) as s:
        rid = _add(s, store, f"ORDER-{store}").id
        s.commit()
    with Session(engine) as s2:
        raw_name = s2.execute(text("SELECT buyer_name FROM order_buyer_pii WHERE id=:i"), {"i": rid}).scalar_one()
        raw_phone = s2.execute(text("SELECT buyer_phone FROM order_buyer_pii WHERE id=:i"), {"i": rid}).scalar_one()
        assert NAME not in str(raw_name) and PHONE not in str(raw_phone)
        obj = s2.get(OrderBuyerPII, rid)
        assert (obj.buyer_name, obj.buyer_phone, obj.buyer_address) == (NAME, PHONE, ADDR)


# ---------------- 默认脱敏 / 掩码 ----------------

def test_mask_functions_and_masked_read(engine) -> None:
    with Session(engine) as s:
        _add(s, STORE_LOCAL, "MASK-1")
        s.commit()
    with Session(engine) as s:
        data = PiiService(s, _ctx()).get_by_order(STORE_LOCAL, "MASK-1", masked=True)
        s.commit()
        assert data["buyer_name"] != NAME and "*" in data["buyer_name"]
        assert not data["buyer_phone"].startswith("0912")
    assert mask_name("王小明") == "王**"
    assert mask_phone("0912-345-678").endswith("678")
    assert mask_address(ADDR).endswith("****")


def test_default_read_masked_true(engine) -> None:
    """默认脱敏（P2-FIX-01 已修复 SEC-P1）：`get_by_order` 默认 `masked=True`，
    默认读取返回**掩码**而非明文；明文路径需 owner/admin + purpose + 审计（见 §1.1）。"""
    default = inspect.signature(PiiService.get_by_order).parameters["masked"].default
    assert default is True
    with Session(engine) as s:
        _add(s, STORE_LOCAL, "DEFMASK-1")
        s.commit()
    with Session(engine) as s:
        data = PiiService(s, _ctx()).get_by_order(STORE_LOCAL, "DEFMASK-1")  # 不传 masked → 默认脱敏
        s.commit()
        assert data["buyer_name"] != NAME and "*" in data["buyer_name"]
        assert data["buyer_phone"] != PHONE


# ---------------- 90 天清理 / 去标识化 ----------------

def test_retention_deidentify_old_vs_fresh(engine, cleanup_gate_on) -> None:
    with Session(engine) as s:
        old = _add(s, STORE_LOCAL, "OLD", days_ago=100)
        fresh = _add(s, STORE_LOCAL, "NEW", days_ago=1)
        s.commit()
        old_id, fresh_id = old.id, fresh.id
        res = PiiRetentionService(s).run_cleanup(now=datetime.utcnow(), mode="deidentify")
        s.commit()
        assert res["processed"] == 1
    with Session(engine) as s2:
        o, f = s2.get(OrderBuyerPII, old_id), s2.get(OrderBuyerPII, fresh_id)
        assert o.status == PIIStatus.DEIDENTIFIED
        assert o.buyer_name is None and o.buyer_phone is None and o.buyer_address is None
        assert f.status == PIIStatus.ACTIVE and f.buyer_name == NAME
        assert any(a.action == "pii.retention_cleanup" for a in s2.execute(select(AuditLog)).scalars())


def test_retention_purge_mode(engine, cleanup_gate_on) -> None:
    with Session(engine) as s:
        rid = _add(s, STORE_CROSSBORDER, "PURGE", days_ago=200).id
        s.commit()
        PiiRetentionService(s).run_cleanup(now=datetime.utcnow(), mode="purge")
        s.commit()
    with Session(engine) as s2:
        assert s2.get(OrderBuyerPII, rid).status == PIIStatus.PURGED


def test_cleanup_disabled_by_default_is_noop(engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """安全语义（P2-FIX-05 生产门控）：默认禁用（PII_CLEANUP_ENABLED 未开 / PII_LEGAL_ACK 缺失）时
    `run_cleanup` 必须 **no-op**：不删除、不改动任何数据，并写 `pii.cleanup_skipped` 审计。"""
    monkeypatch.delenv("PII_CLEANUP_ENABLED", raising=False)
    monkeypatch.delenv("PII_LEGAL_ACK", raising=False)
    get_settings.cache_clear()
    with Session(engine) as s:
        rid = _add(s, STORE_LOCAL, "NOOP-1", days_ago=200).id  # 已过期
        s.commit()
    with Session(engine) as s:
        res = PiiRetentionService(s).run_cleanup(now=datetime.utcnow(), mode="deidentify")
        s.commit()
        assert res.get("skipped") is True
        assert res.get("processed") == 0
    with Session(engine) as s2:
        row = s2.get(OrderBuyerPII, rid)
        assert row.status == PIIStatus.ACTIVE  # 门控生效：未被清理
        assert row.buyer_name == NAME and row.buyer_phone == PHONE  # 数据未改动
        assert any(a.action == "pii.cleanup_skipped" for a in s2.execute(select(AuditLog)).scalars())


# ---------------- 访问控制 + 审计 ----------------

def test_cross_tenant_access_denied_and_audited(engine) -> None:
    with Session(engine) as s:
        rid = _add(s, STORE_LOCAL, "AC-1").id
        s.commit()
    # 跨租户按订单号 -> None（不泄露存在性）
    with Session(engine) as s:
        assert PiiService(s, _ctx(ORG_B)).get_by_order(STORE_LOCAL, "AC-1") is None
    # 跨租户按 id -> TenantAccessError + denied 审计
    with Session(engine) as s:
        with pytest.raises(TenantAccessError):
            PiiService(s, _ctx(ORG_B)).get_by_id(rid)
        s.commit()
        assert any(a.action == "pii.access_denied" for a in s.execute(select(AuditLog)).scalars())


def test_audit_detail_has_no_pii_plaintext(engine) -> None:
    with Session(engine) as s:
        _add(s, STORE_LOCAL, "AUD-1")
        s.commit()
    with Session(engine) as s:
        PiiService(s, _ctx()).get_by_order(STORE_LOCAL, "AUD-1")
        s.commit()
    with Session(engine) as s2:
        for a in s2.execute(select(AuditLog)).scalars():
            blob = str(a.detail)
            assert NAME not in blob and PHONE not in blob and ADDR not in blob


# ---------------- 导出 / 删除（数据主体权利）----------------

def test_export_and_delete_subject_pii(engine) -> None:
    with Session(engine) as s:
        _add(s, STORE_LOCAL, "DSR-1")
        s.commit()
    with Session(engine) as s:
        svc = PiiService(s, _ctx())
        exported = svc.export_subject_pii(STORE_LOCAL, "DSR-1")
        assert exported["buyer_phone"] == PHONE
        assert svc.delete_subject_pii(STORE_LOCAL, "DSR-1") is True
        s.commit()
        acts = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert "pii.export" in acts and "pii.delete" in acts
    with Session(engine) as s2:
        row = s2.execute(select(OrderBuyerPII).where(OrderBuyerPII.external_order_id == "DSR-1")).scalar_one()
        assert row.status == PIIStatus.PURGED and row.buyer_name is None


# ---------------- 物流标签禁存 / Beat / 到期计算 ----------------

def test_no_shipping_label_columns() -> None:
    assert forbidden_label_columns(Base.metadata) == []


def test_beat_task_registered() -> None:
    from app.celery_app import celery_app

    assert "app.tasks.pii_cleanup" in celery_app.tasks
    assert celery_app.conf.beat_schedule["pii-cleanup-daily"]["task"] == "app.tasks.pii_cleanup"


def test_retention_expire_helper_is_90_days() -> None:
    base = datetime(2026, 1, 1)
    assert build_retention_expire_at(base) == base + timedelta(days=90)
