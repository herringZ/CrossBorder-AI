"""P2-002 台湾站 PII 合规测试（合成数据，无需 MySQL/Redis）。

覆盖：
- PII 加密落库（库内密文、ORM 明文）
- 脱敏函数（姓名/电话/地址）
- 90 天到期清理/去标识化（旧数据清理、新数据保留）
- 访问控制（同租户可取；跨租户 None / TenantAccessError + 审计拒绝）
- 导出/删除（数据主体权利）+ 审计
- 不持久化物流标签列（守卫）
- Celery Beat 任务注册
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.models.enums import PIIStatus, Platform, StoreStatus
from app.models.audit import AuditLog
from app.models.organization import Organization
from app.models.pii import OrderBuyerPII
from app.models.store import Store
from app.models.user import User
from app.security.errors import AuthorizationError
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
STORE_A, STORE_B = 101, 201
SECRET_PHONE = "0912-345-678"
SECRET_NAME = "王小明"
SECRET_ADDR = "台北市信義區某路 123 號 5 樓"


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p2-002-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-002-pepper")
    monkeypatch.setenv("AUTH_JWT_SECRET", "p2-002-jwt")
    # 默认开启清理开关供“清理逻辑”测试使用；生产禁用/缺法务确认测试会覆盖此设置。
    monkeypatch.setenv("PII_CLEANUP_ENABLED", "true")
    monkeypatch.setenv("PII_LEGAL_ACK", "unit-test-legal-ack")
    get_settings.cache_clear()

    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="tw-a"),
                Organization(id=ORG_B, name="Org B", slug="tw-b"),
                User(id=7, email="pii@example.com"),
                Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE,
                      name="TW Store A", external_store_id="tw-store-a", status=StoreStatus.ACTIVE),
                Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE,
                      name="TW Store B", external_store_id="tw-store-b", status=StoreStatus.ACTIVE),
            ]
        )
        s.commit()
    yield eng
    eng.dispose()
    get_settings.cache_clear()


def _ctx(org: int = ORG_A, user: int = 7, role: str = "operator") -> TenantContext:
    return TenantContext(organization_id=org, user_id=user, role=role)


def _add_pii(session: Session, org=ORG_A, store=STORE_A, order="TW-ORDER-1", days_ago=1) -> OrderBuyerPII:
    collected = datetime.utcnow() - timedelta(days=days_ago)
    row = OrderBuyerPII(
        organization_id=org,
        store_id=store,
        external_order_id=order,
        region="TW",
        buyer_name=SECRET_NAME,
        buyer_phone=SECRET_PHONE,
        buyer_address=SECRET_ADDR,
        collected_at=collected,
        retention_expire_at=collected + timedelta(days=90),
    )
    session.add(row)
    session.flush()
    return row


def test_pii_encrypted_at_rest(engine) -> None:
    with Session(engine) as s:
        row = _add_pii(s)
        s.commit()
        rid = row.id
    with Session(engine) as s2:
        raw_name = s2.execute(text("SELECT buyer_name FROM order_buyer_pii WHERE id=:i"), {"i": rid}).scalar_one()
        raw_phone = s2.execute(text("SELECT buyer_phone FROM order_buyer_pii WHERE id=:i"), {"i": rid}).scalar_one()
        assert SECRET_NAME not in str(raw_name)
        assert SECRET_PHONE not in str(raw_phone)
        obj = s2.get(OrderBuyerPII, rid)
        assert obj.buyer_name == SECRET_NAME
        assert obj.buyer_phone == SECRET_PHONE
        assert obj.buyer_address == SECRET_ADDR


def test_mask_functions() -> None:
    assert mask_name("王小明") == "王**"
    assert mask_phone("0912-345-678").endswith("678")
    assert not mask_phone("0912-345-678").startswith("0912")
    assert mask_address(SECRET_ADDR).endswith("****")


def test_retention_cleanup_deidentify(engine) -> None:
    with Session(engine) as s:
        old = _add_pii(s, order="TW-OLD", days_ago=100)   # 已超 90 天
        fresh = _add_pii(s, order="TW-NEW", days_ago=1)   # 未到期
        s.commit()
        old_id, fresh_id = old.id, fresh.id

        result = PiiRetentionService(s).run_cleanup(now=datetime.utcnow(), mode="deidentify")
        s.commit()
        assert result["processed"] == 1

    with Session(engine) as s2:
        o = s2.get(OrderBuyerPII, old_id)
        f = s2.get(OrderBuyerPII, fresh_id)
        assert o.status == PIIStatus.DEIDENTIFIED
        assert o.buyer_name is None and o.buyer_phone is None and o.buyer_address is None
        assert o.deidentified_at is not None
        assert f.status == PIIStatus.ACTIVE
        assert f.buyer_name == SECRET_NAME  # 未到期不动
        # 审计记录存在
        acts = [a.action for a in s2.execute(select(AuditLog)).scalars()]
        assert "pii.retention_cleanup" in acts


def test_retention_cleanup_purge_mode(engine) -> None:
    with Session(engine) as s:
        old = _add_pii(s, order="TW-PURGE", days_ago=200)
        s.commit()
        rid = old.id
        PiiRetentionService(s).run_cleanup(now=datetime.utcnow(), mode="purge")
        s.commit()
    with Session(engine) as s2:
        assert s2.get(OrderBuyerPII, rid).status == PIIStatus.PURGED


def test_cleanup_disabled_by_default_is_noop(engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PII_CLEANUP_ENABLED", raising=False)
    monkeypatch.delenv("PII_LEGAL_ACK", raising=False)
    get_settings.cache_clear()
    with Session(engine) as s:
        old = _add_pii(s, order="TW-DISABLED", days_ago=200)
        s.commit()
        rid = old.id
        result = PiiRetentionService(s).run_cleanup(now=datetime.utcnow(), mode="deidentify")
        s.commit()
        assert result["skipped"] is True
        assert result["processed"] == 0
        assert "PII_CLEANUP_ENABLED" in result["reason"]
    with Session(engine) as s2:
        row = s2.get(OrderBuyerPII, rid)
        assert row.status == PIIStatus.ACTIVE  # 未被清理
        assert row.buyer_name == SECRET_NAME
        acts = [a.action for a in s2.execute(select(AuditLog)).scalars()]
        assert "pii.cleanup_skipped" in acts


def test_cleanup_requires_legal_ack(engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PII_CLEANUP_ENABLED", "true")
    monkeypatch.delenv("PII_LEGAL_ACK", raising=False)
    get_settings.cache_clear()
    with Session(engine) as s:
        old = _add_pii(s, order="TW-NOACK", days_ago=200)
        s.commit()
        rid = old.id
        result = PiiRetentionService(s).run_cleanup(now=datetime.utcnow(), mode="deidentify")
        s.commit()
        assert result["skipped"] is True and result["processed"] == 0
        assert "PII_LEGAL_ACK" in result["reason"]
    with Session(engine) as s2:
        assert s2.get(OrderBuyerPII, rid).status == PIIStatus.ACTIVE


def test_cleanup_production_requires_legal_ack(engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PII_CLEANUP_ENABLED", "true")
    monkeypatch.delenv("PII_LEGAL_ACK", raising=False)
    get_settings.cache_clear()
    with Session(engine) as s:
        old = _add_pii(s, order="TW-PROD-NOACK", days_ago=200)
        s.commit()
        rid = old.id
        result = PiiRetentionService(s).run_cleanup(now=datetime.utcnow(), mode="purge")
        s.commit()
        assert result["skipped"] is True and result["processed"] == 0
        assert "production requires PII_LEGAL_ACK" in result["reason"]
    with Session(engine) as s2:
        assert s2.get(OrderBuyerPII, rid).status == PIIStatus.ACTIVE


def test_access_control_and_audit(engine) -> None:
    with Session(engine) as s:
        row = _add_pii(s)
        s.commit()
        rid = row.id

    # 同租户默认返回“脱敏”数据（SEC-P1：默认 masked=True）+ 审计
    with Session(engine) as s:
        svc = PiiService(s, _ctx(ORG_A))
        data = svc.get_by_order(STORE_A, "TW-ORDER-1")
        assert data["buyer_name"] != SECRET_NAME  # 已脱敏
        assert data["buyer_name"] == mask_name(SECRET_NAME)
        assert data["buyer_phone"] != SECRET_PHONE
        assert data["buyer_address"] == mask_address(SECRET_ADDR)
        s.commit()
        reads = [a for a in s.execute(select(AuditLog)).scalars() if a.action == "pii.read"]
        assert reads and reads[-1].detail["masked"] is True

    # 跨租户：按订单查询返回 None（不泄露）；按 id 直取抛 TenantAccessError 并记 denied 审计
    with Session(engine) as s:
        data_b = PiiService(s, _ctx(ORG_B)).get_by_order(STORE_A, "TW-ORDER-1")
        assert data_b is None
    with Session(engine) as s:
        svc_b = PiiService(s, _ctx(ORG_B))
        with pytest.raises(TenantAccessError):
            svc_b.get_by_id(rid)
        s.commit()
        denied = [a for a in s.execute(select(AuditLog)).scalars() if a.action == "pii.access_denied"]
        assert len(denied) >= 1


def test_default_masked_true(engine) -> None:
    with Session(engine) as s:
        _add_pii(s, order="TW-MASK")
        s.commit()
    with Session(engine) as s:
        data = PiiService(s, _ctx(ORG_A, role="operator")).get_by_order(STORE_A, "TW-MASK")
        # 默认即脱敏
        assert data["buyer_name"] == mask_name(SECRET_NAME)
        assert data["buyer_phone"] == mask_phone(SECRET_PHONE)
        assert data["buyer_address"] == mask_address(SECRET_ADDR)
        assert SECRET_NAME not in json.dumps(data, ensure_ascii=False)
        assert SECRET_PHONE not in json.dumps(data, ensure_ascii=False)


def test_raw_pii_requires_role_and_purpose_with_audit(engine) -> None:
    with Session(engine) as s:
        _add_pii(s, order="TW-RAW")
        s.commit()

    # operator 显式明文 -> 403(AuthorizationError) + 拒绝审计
    with Session(engine) as s:
        with pytest.raises(AuthorizationError):
            PiiService(s, _ctx(ORG_A, role="operator")).get_by_order(
                STORE_A, "TW-RAW", masked=False, purpose="need"
            )
        s.commit()
        denied = [a for a in s.execute(select(AuditLog)).scalars() if a.action == "pii.access_denied"]
        assert any(a.detail.get("reason") == "raw_pii_requires_privileged_role" for a in denied)
        # 拒绝审计不含明文
        blob = json.dumps([a.detail for a in denied], ensure_ascii=False)
        assert SECRET_NAME not in blob and SECRET_PHONE not in blob

    # admin 明文但缺 purpose -> 拒绝
    with Session(engine) as s:
        with pytest.raises(AuthorizationError):
            PiiService(s, _ctx(ORG_A, user=8, role="admin")).get_by_order(
                STORE_A, "TW-RAW", masked=False
            )

    # admin + purpose -> 返回明文，且审计 masked=False、含 purpose、不含明文
    with Session(engine) as s:
        data = PiiService(s, _ctx(ORG_A, user=8, role="admin")).get_by_order(
            STORE_A, "TW-RAW", masked=False, purpose="fraud_investigation"
        )
        assert data["buyer_name"] == SECRET_NAME
        s.commit()
        reads = [a for a in s.execute(select(AuditLog)).scalars() if a.action == "pii.read"]
        raw_reads = [a for a in reads if a.detail and a.detail.get("masked") is False]
        assert raw_reads and raw_reads[-1].detail.get("purpose") == "fraud_investigation"
        blob = json.dumps([a.detail for a in raw_reads], ensure_ascii=False)
        assert SECRET_NAME not in blob and SECRET_PHONE not in blob and SECRET_ADDR not in blob


def test_export_and_delete(engine) -> None:
    with Session(engine) as s:
        _add_pii(s, order="TW-DSR")
        s.commit()
    with Session(engine) as s:
        svc = PiiService(s, _ctx(ORG_A))
        exported = svc.export_subject_pii(STORE_A, "TW-DSR")
        assert exported["buyer_phone"] == SECRET_PHONE
        assert svc.delete_subject_pii(STORE_A, "TW-DSR") is True
        s.commit()
        acts = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert "pii.export" in acts and "pii.delete" in acts
    with Session(engine) as s2:
        row = s2.execute(select(OrderBuyerPII).where(OrderBuyerPII.external_order_id == "TW-DSR")).scalar_one()
        assert row.status == PIIStatus.PURGED
        assert row.buyer_name is None and row.buyer_phone is None and row.buyer_address is None


def test_no_shipping_label_persistence() -> None:
    assert forbidden_label_columns(Base.metadata) == []


def test_celery_beat_registered() -> None:
    from app.celery_app import celery_app

    assert "app.tasks.pii_cleanup" in celery_app.tasks
    assert celery_app.conf.beat_schedule["pii-cleanup-daily"]["task"] == "app.tasks.pii_cleanup"


def test_retention_expire_helper() -> None:
    base = datetime(2026, 1, 1, 0, 0, 0)
    assert build_retention_expire_at(base) == base + timedelta(days=90)
