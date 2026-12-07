"""P2.6-005 OBS-1 QA · 删除流程事务一致性独立回归锁（QA-OWNED）。

独立复核 P2.6-005 安全整改的核心安全不变量（不复用实现方测试，独立断言）：

  绝不在 ``delete_subject_pii`` 已 flush 部分 PII 删除后先 ``commit()`` 再抛错；
  执行失败必须先 ``rollback()``（丢弃部分删除），再在**独立事务**置 DSR=FAILED + 记
  ``pii.delete_failed``（fail-closed），且 ``pii.delete_started`` 因先行独立提交而不丢失，
  N1 顺序（started → failed，无 executed）保持；删除成功时 ``delete_executed`` 仅在真正删除后记录。

覆盖（8 类）：
- OBS-1-A partial flush 后异常 → 部分删除被回滚（PII 完整恢复），DSR=failed。
- OBS-1-B delete_started 独立提交而不随删除事务回滚丢失（审计持久化证据）。
- OBS-1-C 失败态 result 记录 error 类型、无 PII 明文、completed_at 为空。
- OBS-1-D 成功 N1 顺序：started 先于 executed，且 PII 置 PURGED。
- OBS-1-E delete_executed 审计失败 → 503 fail-closed 且回滚删除（PII 完整、未 completed）。
- OBS-1-F 跨租户删除请求/读取被拒（403）。
- OBS-1-G 未审批直接 confirm → 403，不执行删除。
- OBS-1-H 重复 confirm 幂等（completed 后仅一次 delete_executed）。

真实环境 = NOT VERIFIED：内存 SQLite；真实 MySQL8 事务/回滚、真实 Redis/Celery = 未验证。
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.audit import AuditLog
from app.models.enums import MemberRole, MemberStatus, PIIStatus, Platform, StoreStatus
from app.models.organization import Organization, OrganizationMember
from app.models.pii import OrderBuyerPII
from app.models.pii_dsr import PiiDsrRequest
from app.models.store import Store
from app.models.user import User
from app.security.jwt import encode_hs256
from app.security.membership import membership_cache
from app.services.audit_service import AuditService
from app.services.rate_limit import InMemoryRateLimitStore, reset_rate_limit_store_for_tests

TEST_SECRET = "p2-6-005-qa-jwt-secret"
ORG_A, ORG_B = 31, 32
USER_OWNER = 71
USER_ADMIN = 72
STORE_A, STORE_B = 1301, 2301

SECRET_NAME = "陳大文"
SECRET_PHONE = "0987-654-321"
SECRET_ADDR = "新北市板橋區測試路 88 號"
ORDER_ID = "QA-OBS1-DEL-1"


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p2-6-005-qa-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-6-005-qa-pepper")
    monkeypatch.setenv("MEMBERSHIP_CACHE_ENABLED", "false")
    monkeypatch.setenv("PII_DSR_DOWNLOAD_TTL_SECONDS", "900")
    monkeypatch.setenv("PII_DSR_RATE_LIMIT_PER_WINDOW", "1000")
    monkeypatch.setenv("PII_DSR_RATE_LIMIT_WINDOW_SECONDS", "60")
    monkeypatch.setenv("PII_DSR_EXPORT_DIR", str(tmp_path))
    get_settings.cache_clear()
    reset_rate_limit_store_for_tests(InMemoryRateLimitStore())

    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a"),
                Organization(id=ORG_B, name="Org B", slug="org-b"),
                User(id=USER_OWNER, email="obs-owner@a.com"),
                User(id=USER_ADMIN, email="obs-admin@a.com"),
                OrganizationMember(id=1, organization_id=ORG_A, user_id=USER_OWNER,
                                   role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_A, user_id=USER_ADMIN,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=3, organization_id=ORG_B, user_id=USER_OWNER,
                                   role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
                Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="SA",
                      external_store_id="sa", status=StoreStatus.ACTIVE),
                Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="SB",
                      external_store_id="sb", status=StoreStatus.ACTIVE),
            ]
        )
        s.commit()
    with Session(eng) as s:
        now = datetime.utcnow()
        s.add(OrderBuyerPII(
            organization_id=ORG_A, store_id=STORE_A, external_order_id=ORDER_ID, region="TW",
            buyer_name=SECRET_NAME, buyer_phone=SECRET_PHONE, buyer_address=SECRET_ADDR,
            collected_at=now, retention_expire_at=now + timedelta(days=90),
        ))
        s.commit()
    membership_cache.clear()
    yield eng
    membership_cache.clear()
    reset_rate_limit_store_for_tests(InMemoryRateLimitStore())
    eng.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def client(engine):
    def _override_get_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _token(org: int = ORG_A, user: int = USER_OWNER, role: str = "owner") -> str:
    now = int(time.time())
    return encode_hs256(
        {"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + 600}, TEST_SECRET
    )


def _hdr(org: int = ORG_A, user: int = USER_OWNER, role: str = "owner") -> dict:
    return {"Authorization": f"Bearer {_token(org, user, role)}"}


def _create_delete(client, *, org=ORG_A, user=USER_OWNER, role="owner",
                   store=STORE_A, idem="qa-d1"):
    headers = _hdr(org, user, role)
    headers["Idempotency-Key"] = idem
    return client.post(
        "/api/v1/pii/deletion-requests",
        json={"store_id": store, "external_order_id": ORDER_ID, "reason": "PDPA erasure"},
        headers=headers,
    )


def _approve(client, approval_id: int, who: dict):
    return client.post(f"/api/v1/approvals/{approval_id}/approve",
                       json={"reason": "ok"}, headers=who)


def _confirm(client, dsr_id: int, token: str | None, who: dict):
    payload = {} if token is None else {"confirm_token": token}
    return client.post(f"/api/v1/pii/deletion-requests/{dsr_id}/confirm",
                       json=payload, headers=who)


def _audit_rows(session: Session) -> list[AuditLog]:
    return list(session.execute(select(AuditLog).order_by(AuditLog.id)).scalars())


def _pii_row(session: Session) -> OrderBuyerPII:
    return session.execute(
        select(OrderBuyerPII).where(OrderBuyerPII.external_order_id == ORDER_ID)
    ).scalar_one()


# ---------------------------------------------------------------------------
# OBS-1-A / B：partial flush 后异常 -> 回滚；delete_started 独立提交不丢失
# ---------------------------------------------------------------------------
def test_obs1_a_partial_flush_rolled_back(client, engine, monkeypatch):
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="obs-a")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    def _partial_then_boom(self, store_id, external_order_id):
        obj = self.repo.get_by_order(store_id, external_order_id)
        # 复现 delete_subject_pii 的「部分删除 + flush」后崩溃
        obj.buyer_name = None
        obj.buyer_phone = None
        obj.buyer_address = None
        obj.status = PIIStatus.PURGED
        self.session.flush()
        raise RuntimeError("delete backend down after partial flush")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _partial_then_boom)
    c = _confirm(client, body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 400, c.text

    with Session(engine) as s:
        row = _pii_row(s)
        # 核心不变量：部分删除必须被回滚，绝不 commit 部分删除
        assert row.status != PIIStatus.PURGED, "OBS-1：不得持久化部分删除"
        assert row.buyer_name == SECRET_NAME
        assert row.buyer_phone == SECRET_PHONE
        assert row.buyer_address == SECRET_ADDR
        assert s.get(PiiDsrRequest, body["id"]).status.value == "failed"


def test_obs1_b_started_committed_independently(client, engine, monkeypatch):
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="obs-b")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    def _boom(self, *a, **k):
        raise RuntimeError("delete down before mutation")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _boom)
    c = _confirm(client, body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 400, c.text

    with Session(engine) as s:
        rows = _audit_rows(s)
        actions = [a.action for a in rows]
        # delete_started 在删除事务回滚后仍持久存在（独立事务先行提交）
        assert "pii.delete_started" in actions
        assert "pii.delete_failed" in actions
        assert "pii.delete_executed" not in actions
        # N1 顺序：started 在 failed 之前
        started = next(a for a in rows if a.action == "pii.delete_started")
        failed = next(a for a in rows if a.action == "pii.delete_failed")
        assert started.id < failed.id


# ---------------------------------------------------------------------------
# OBS-1-C：失败态 result 记录 error 类型、无 PII 明文、completed_at 为空
# ---------------------------------------------------------------------------
def test_obs1_c_failure_result_consistency(client, engine, monkeypatch):
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="obs-c")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    def _boom(self, *a, **k):
        raise RuntimeError("delete down")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _boom)
    c = _confirm(client, body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 400, c.text

    with Session(engine) as s:
        req = s.get(PiiDsrRequest, body["id"])
        assert req.status.value == "failed"
        assert req.completed_at is None
        assert req.result and req.result.get("error") == "RuntimeError"
        blob = json.dumps(req.result, ensure_ascii=False)
        assert SECRET_NAME not in blob and SECRET_PHONE not in blob and SECRET_ADDR not in blob
        assert _pii_row(s).status != PIIStatus.PURGED


# ---------------------------------------------------------------------------
# OBS-1-D：成功 N1 顺序（started < executed）+ PII PURGED
# ---------------------------------------------------------------------------
def test_obs1_d_success_n1_order(client, engine):
    r = _create_delete(client, idem="obs-d")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    c = _confirm(client, body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 200 and c.json()["status"] == "completed"

    with Session(engine) as s:
        rows = _audit_rows(s)
        actions = [a.action for a in rows]
        assert "pii.delete_started" in actions and "pii.delete_executed" in actions
        started = next(a for a in rows if a.action == "pii.delete_started")
        executed = next(a for a in rows if a.action == "pii.delete_executed")
        assert started.id < executed.id
        row = _pii_row(s)
        assert row.status == PIIStatus.PURGED
        assert row.buyer_name is None and row.buyer_phone is None and row.buyer_address is None


# ---------------------------------------------------------------------------
# OBS-1-E：delete_executed 审计失败 -> 503 fail-closed + 回滚（PII 完整）
# ---------------------------------------------------------------------------
def test_obs1_e_executed_audit_failure_rollback(client, engine, monkeypatch):
    r = _create_delete(client, idem="obs-e")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    orig = AuditService.record

    def _sel(self, action, *a, **k):
        if action == "pii.delete_executed":
            raise RuntimeError("audit down on delete success")
        return orig(self, action, *a, **k)

    monkeypatch.setattr(AuditService, "record", _sel)
    c = _confirm(client, body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 503, c.text
    assert c.json()["code"] == "audit_failed"
    with Session(engine) as s:
        row = _pii_row(s)
        assert row.status != PIIStatus.PURGED
        assert row.buyer_name == SECRET_NAME
        assert s.get(PiiDsrRequest, body["id"]).status.value != "completed"
        actions = [a.action for a in _audit_rows(s)]
        assert "pii.delete_executed" not in actions


# ---------------------------------------------------------------------------
# OBS-1-F：跨租户删除请求/读取被拒
# ---------------------------------------------------------------------------
def test_obs1_f_cross_tenant_rejected(client):
    r = _create_delete(client, idem="obs-f")
    dsr_id = r.json()["id"]
    g = client.get(f"/api/v1/pii/deletion-requests/{dsr_id}",
                   headers=_hdr(ORG_B, USER_OWNER, "owner"))
    assert g.status_code == 403, g.text
    r2 = _create_delete(client, org=ORG_B, user=USER_OWNER, role="owner",
                        store=STORE_A, idem="obs-f-cross")
    assert r2.status_code == 403, r2.text


# ---------------------------------------------------------------------------
# OBS-1-G：未审批直接 confirm -> 403，不执行删除
# ---------------------------------------------------------------------------
def test_obs1_g_without_approval_no_delete(client, engine):
    r = _create_delete(client, idem="obs-g")
    body = r.json()
    c = _confirm(client, body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 403, c.text
    assert c.json().get("code") == "approval_required"
    with Session(engine) as s:
        assert _pii_row(s).status != PIIStatus.PURGED
        assert s.get(PiiDsrRequest, body["id"]).status.value != "completed"


# ---------------------------------------------------------------------------
# OBS-1-H：重复 confirm 幂等（completed 后仅一次 delete_executed）
# ---------------------------------------------------------------------------
def test_obs1_h_repeat_confirm_idempotent(client, engine):
    r = _create_delete(client, idem="obs-h")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    c1 = _confirm(client, body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c1.status_code == 200 and c1.json()["status"] == "completed"
    c2 = _confirm(client, body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c2.status_code == 200 and c2.json()["status"] == "completed"
    with Session(engine) as s:
        assert [a.action for a in _audit_rows(s)].count("pii.delete_executed") == 1
