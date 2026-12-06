"""P1-005 审计日志与审批流测试。

覆盖：
- AuditService 记录 + 脱敏（敏感键/密钥明文不落库）
- 审批状态机：pending -> approved / rejected / cancelled；非法流转
- 审批 API：创建 / 列表 / 查看 / 审批（角色校验）/ 跨租户 403 / 不存在 404
- 审批守卫（requires_approval 装饰器）：未审批拒绝、审批通过放行、动作不匹配拒绝
使用内存 SQLite，无需 MySQL/Redis。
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
from app.models.enums import ApprovalStatus, MemberRole, MemberStatus
from app.models.organization import Organization, OrganizationMember
from app.models.user import User
from app.security.approval import ApprovalRequiredError, requires_approval
from app.security.jwt import encode_hs256
from app.security.membership import membership_cache
from app.security.tenant import TenantContext
from app.services.approval_service import ApprovalService
from app.services.audit_service import AuditService

TEST_SECRET = "unit-test-jwt-secret-please-change"
ORG_A = 1
ORG_B = 2
PEPPER = "unit-test-license-pepper"


@pytest.fixture()
def env_engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "unit-test-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", PEPPER)
    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a"),
                Organization(id=ORG_B, name="Org B", slug="org-b"),
                User(id=7, email="op-a@example.com"),
                User(id=8, email="admin-a@example.com"),
                # SEC-1：成员实时校验所需
                OrganizationMember(
                    id=1, organization_id=ORG_A, user_id=7,
                    role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE,
                ),
                OrganizationMember(
                    id=2, organization_id=ORG_A, user_id=8,
                    role=MemberRole.ADMIN, status=MemberStatus.ACTIVE,
                ),
                OrganizationMember(
                    id=3, organization_id=ORG_B, user_id=8,
                    role=MemberRole.ADMIN, status=MemberStatus.ACTIVE,
                ),
            ]
        )
        s.commit()
    membership_cache.clear()
    yield engine
    engine.dispose()
    membership_cache.clear()
    get_settings.cache_clear()


@pytest.fixture()
def client(env_engine, monkeypatch: pytest.MonkeyPatch):
    engine = env_engine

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


def make_token(org: int, user: int = 7, role: str = "operator") -> str:
    now = int(time.time())
    return encode_hs256(
        {"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + 600},
        TEST_SECRET,
    )


def hdr(org: int, user: int = 7, role: str = "operator") -> dict:
    return {"Authorization": f"Bearer {make_token(org, user, role)}"}


# --- 审计脱敏 ---

def test_audit_service_records_and_redacts(env_engine) -> None:
    with Session(env_engine) as s:
        svc = AuditService(s)
        entry = svc.record(
            "store.update",
            organization_id=ORG_A,
            actor_user_id=7,
            object_type="store",
            object_id=101,
            detail={
                "access_token": "SUPER-SECRET-TOKEN",
                "password": "p@ss",
                "note": f"pepper={PEPPER}",
                "fields": ["name"],
            },
        )
        s.commit()
        row = s.get(AuditLog, entry.id)
        assert row is not None
        assert row.action == "store.update"
        assert row.result.value == "success"
        assert row.detail["access_token"] == "***REDACTED***"
        assert row.detail["password"] == "***REDACTED***"
        dumped = json.dumps(row.detail, ensure_ascii=False)
        assert "SUPER-SECRET-TOKEN" not in dumped
        assert PEPPER not in dumped  # 已知密钥明文被抹除
        assert row.detail["fields"] == ["name"]


# --- 审批 API 流程 ---

def test_approval_api_full_flow(client: TestClient, env_engine) -> None:
    # 创建（operator）
    r = client.post(
        "/api/v1/approvals",
        headers=hdr(ORG_A, role="operator"),
        json={
            "action": "store.delete",
            "object_type": "store",
            "object_id": "101",
            "payload": {"token": "LEAK-TOKEN", "target": "store-101"},
        },
    )
    assert r.status_code == 201, r.text
    created = r.json()
    rid = created["id"]
    assert created["status"] == "pending"
    assert created["organization_id"] == ORG_A

    # payload 中的 token 已脱敏入库
    with Session(env_engine) as s:
        row = s.get(ApprovalRequest, rid)
        assert row.payload["token"] == "***REDACTED***"

    # 列表
    lr = client.get("/api/v1/approvals", headers=hdr(ORG_A))
    assert lr.status_code == 200
    assert lr.json()["total"] == 1

    # 审批通过（admin）
    ar = client.post(
        f"/api/v1/approvals/{rid}/approve",
        headers=hdr(ORG_A, user=8, role="admin"),
        json={"reason": "looks good"},
    )
    assert ar.status_code == 200, ar.text
    assert ar.json()["status"] == "approved"

    # 审计写入
    with Session(env_engine) as s:
        actions = [
            a.action
            for a in s.execute(
                select(AuditLog).where(AuditLog.organization_id == ORG_A)
            ).scalars()
        ]
    assert "approval.create" in actions
    assert "approval.approved" in actions


def test_approval_requires_admin_role(client: TestClient) -> None:
    r = client.post(
        "/api/v1/approvals",
        headers=hdr(ORG_A, role="operator"),
        json={"action": "store.delete", "object_type": "store", "object_id": "1"},
    )
    rid = r.json()["id"]
    # operator 不能审批
    ar = client.post(
        f"/api/v1/approvals/{rid}/approve",
        headers=hdr(ORG_A, role="operator"),
        json={"reason": "x"},
    )
    assert ar.status_code == 403


def test_approval_cross_tenant_and_not_found(client: TestClient) -> None:
    r = client.post(
        "/api/v1/approvals",
        headers=hdr(ORG_A, role="operator"),
        json={"action": "store.delete", "object_type": "store", "object_id": "1"},
    )
    rid = r.json()["id"]
    # 跨租户 -> 403
    cross = client.get(f"/api/v1/approvals/{rid}", headers=hdr(ORG_B, user=8, role="admin"))
    assert cross.status_code == 403
    # 不存在 -> 404
    nf = client.get("/api/v1/approvals/99999", headers=hdr(ORG_A, user=8, role="admin"))
    assert nf.status_code == 404


def test_invalid_transition_409(client: TestClient) -> None:
    r = client.post(
        "/api/v1/approvals",
        headers=hdr(ORG_A, role="operator"),
        json={"action": "store.delete", "object_type": "store", "object_id": "1"},
    )
    rid = r.json()["id"]
    client.post(f"/api/v1/approvals/{rid}/approve", headers=hdr(ORG_A, user=8, role="admin"), json={})
    # 再次审批 -> 409
    again = client.post(
        f"/api/v1/approvals/{rid}/approve",
        headers=hdr(ORG_A, user=8, role="admin"),
        json={},
    )
    assert again.status_code == 409


# --- 审批守卫装饰器 ---

class _DummySensitiveService:
    """模拟业务 Service（仅演示审批守卫框架）。"""

    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context

    @requires_approval("store.delete")
    def delete_store(self, store_id: int, *, approval_id: int | None = None) -> str:
        return f"deleted:{store_id}"


def test_requires_approval_guard(env_engine) -> None:
    ctx = TenantContext(organization_id=ORG_A, user_id=7, role="operator")
    with Session(env_engine) as s:
        svc = _DummySensitiveService(s, ctx)
        approval = ApprovalService(s, ctx).create(
            "store.delete", object_type="store", object_id="101"
        )
        s.commit()
        # 未审批 -> 拒绝
        with pytest.raises(ApprovalRequiredError):
            svc.delete_store(101, approval_id=approval.id)
        # 审批通过后放行
        ApprovalService(s, ctx).approve(approval.id, decided_by_user_id=8, reason="ok")
        s.commit()
        assert svc.delete_store(101, approval_id=approval.id) == "deleted:101"
        # 缺少 approval_id -> 拒绝
        with pytest.raises(ApprovalRequiredError):
            svc.delete_store(101)
        # 动作不匹配 -> 拒绝
        other = ApprovalService(s, ctx).create("price.update", object_type="store", object_id="101")
        s.commit()
        with pytest.raises(ApprovalRequiredError):
            svc.delete_store(101, approval_id=other.id)
