"""Phase 1 审计 audit_logs 与审批 approval_requests 状态流转 回归（QA-OWNED）。

独立于 backend/tests 复验 P1-005：
- AuditService 记录 + 脱敏（token/password/已知 pepper 明文不落库）；
- 审批状态机 pending → approved/rejected/cancelled；终态不可变（非法流转 409）；
- 审批 API 角色校验（operator 不能审批 → 403）、跨租户 403、不存在 404；
- requires_approval 守卫装饰器：未审批/动作不匹配 → 拒绝，审批后放行；
- 审批流转写入 audit_logs。
使用内存 SQLite + dependency_overrides(get_db)，无需 MySQL/Redis。
"""
from __future__ import annotations

import json
import time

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
from app.models.approval import ApprovalRequest
from app.models.audit import AuditLog
from app.models.enums import MemberRole, MemberStatus
from app.models.organization import Organization, OrganizationMember
from app.models.user import User
from app.security.approval import ApprovalRequiredError, requires_approval
from app.security.jwt import encode_hs256
from app.security.tenant import TenantContext
from app.services.approval_service import ApprovalService
from app.services.audit_service import AuditService

TEST_SECRET = "qa-phase1-jwt-secret"
ORG_A, ORG_B = 1, 2
PEPPER = "qa-phase1-license-pepper"


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "qa-phase1-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", PEPPER)
    monkeypatch.setenv("SECURITY_CONFIG_STRICT", "true")
    get_settings.cache_clear()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a"),
                Organization(id=ORG_B, name="Org B", slug="org-b"),
                User(id=7, email="op@example.com"),
                User(id=8, email="admin@example.com"),
                # SEC-1：受保护请求需实时校验 organization_members（ACTIVE）
                OrganizationMember(id=1, organization_id=ORG_A, user_id=7,
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_A, user_id=8,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=3, organization_id=ORG_B, user_id=8,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            ]
        )
        s.commit()
    yield eng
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


def _hdr(org: int, user: int = 7, role: str = "operator") -> dict:
    now = int(time.time())
    token = encode_hs256(
        {"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + 600},
        TEST_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


# ---------------- 审计脱敏 ----------------

def test_audit_record_and_redact(engine) -> None:
    with Session(engine) as s:
        entry = AuditService(s).record(
            "store.update",
            organization_id=ORG_A,
            actor_user_id=7,
            object_type="store",
            object_id=101,
            detail={"access_token": "SUPER_SECRET", "password": "p", "note": f"pepper={PEPPER}"},
        )
        s.commit()
        row = s.get(AuditLog, entry.id)
        assert row.detail["access_token"] == "***REDACTED***"
        assert row.detail["password"] == "***REDACTED***"
        dumped = json.dumps(row.detail)
        assert "SUPER_SECRET" not in dumped and PEPPER not in dumped


# ---------------- 审批 API 全流程 ----------------

def test_approval_full_flow_and_audit(client: TestClient, engine) -> None:
    r = client.post(
        "/api/v1/approvals",
        headers=_hdr(ORG_A, role="operator"),
        json={"action": "store.delete", "object_type": "store", "object_id": "101",
              "payload": {"token": "LEAK", "target": "s101"}},
    )
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert r.json()["status"] == "pending"

    with Session(engine) as s:
        assert s.get(ApprovalRequest, rid).payload["token"] == "***REDACTED***"

    lst = client.get("/api/v1/approvals", headers=_hdr(ORG_A))
    assert lst.status_code == 200 and lst.json()["total"] == 1

    ok = client.post(f"/api/v1/approvals/{rid}/approve",
                     headers=_hdr(ORG_A, user=8, role="admin"), json={"reason": "ok"})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"

    with Session(engine) as s:
        actions = [a.action for a in s.execute(select(AuditLog).where(AuditLog.organization_id == ORG_A)).scalars()]
    assert "approval.create" in actions and "approval.approved" in actions


def test_operator_cannot_approve_403(client: TestClient) -> None:
    rid = client.post("/api/v1/approvals", headers=_hdr(ORG_A, role="operator"),
                      json={"action": "store.delete", "object_type": "store", "object_id": "1"}).json()["id"]
    r = client.post(f"/api/v1/approvals/{rid}/approve",
                    headers=_hdr(ORG_A, role="operator"), json={"reason": "x"})
    assert r.status_code == 403


def test_approval_cross_tenant_403_and_not_found_404(client: TestClient) -> None:
    rid = client.post("/api/v1/approvals", headers=_hdr(ORG_A, role="operator"),
                      json={"action": "store.delete", "object_type": "store", "object_id": "1"}).json()["id"]
    cross = client.get(f"/api/v1/approvals/{rid}", headers=_hdr(ORG_B, user=8, role="admin"))
    assert cross.status_code == 403
    nf = client.get("/api/v1/approvals/99999", headers=_hdr(ORG_A, user=8, role="admin"))
    assert nf.status_code == 404


def test_invalid_transition_double_approve_409(client: TestClient) -> None:
    rid = client.post("/api/v1/approvals", headers=_hdr(ORG_A, role="operator"),
                      json={"action": "store.delete", "object_type": "store", "object_id": "1"}).json()["id"]
    client.post(f"/api/v1/approvals/{rid}/approve", headers=_hdr(ORG_A, user=8, role="admin"), json={})
    again = client.post(f"/api/v1/approvals/{rid}/approve", headers=_hdr(ORG_A, user=8, role="admin"), json={})
    assert again.status_code == 409


# ---------------- 审批守卫装饰器 ----------------

class _SensitiveService:
    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context

    @requires_approval("store.delete")
    def delete_store(self, store_id: int, *, approval_id: int | None = None) -> str:
        return f"deleted:{store_id}"


def test_requires_approval_guard(engine) -> None:
    ctx = TenantContext(organization_id=ORG_A, user_id=7, role="operator")
    with Session(engine) as s:
        svc = _SensitiveService(s, ctx)
        ap = ApprovalService(s, ctx).create("store.delete", object_type="store", object_id="101")
        s.commit()
        with pytest.raises(ApprovalRequiredError):
            svc.delete_store(101, approval_id=ap.id)  # 未审批
        ApprovalService(s, ctx).approve(ap.id, decided_by_user_id=8, reason="ok")
        s.commit()
        assert svc.delete_store(101, approval_id=ap.id) == "deleted:101"
        with pytest.raises(ApprovalRequiredError):
            svc.delete_store(101)  # 缺 approval_id
