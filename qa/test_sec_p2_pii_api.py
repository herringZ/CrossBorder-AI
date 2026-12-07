"""P2.6-003 SEC-P2 QA · PII 导出/删除受控 API 安全测试矩阵（QA-OWNED，SP2-M01~M10 + reviewer F1~F7）。

独立复核 CTO P2.6-003 任务书 + `docs/P2_6_003_004_CONTRACT.md` §1/§3，并**对齐 reviewer
needs_revision 的 F1~F7 修复后正确行为**（不硬编码旧行为）。内存 SQLite + 合成 PII，
API 全链路经 FastAPI TestClient（无 MySQL / Redis / 网络）。

矩阵映射（本批 SP2-M01~M10；任务书列出的 12 项控制点全部落到真实断言）：
- SP2-M01 授权矩阵（未授权）：无 token 401；operator/viewer 发起/确认 403；读状态脱敏允许。
- SP2-M02 跨租户隔离：按 store/id → 403；按订单 → 404（不泄露存在性）。
- SP2-M03 越权导出：operator/viewer 发起/确认/下载 403；跨租户导出 403。
- SP2-M04 越权删除：operator 发起/确认删除 403；跨租户删除 403；owner 正常删除正向。
- SP2-M05 自审批（maker-checker）+ 二次确认 token 绑定发起人（F5）：
  申请人==审批人 → 403 + pii.access_denied；缺审批 confirm 403；他人用发起人 token → 拒绝。
- SP2-M06 重复提交幂等：同 (org, Idempotency-Key) 返回同一 DSR；不同 key → 新请求。
- SP2-M07 重复确认/终态不可变 + 状态机（F4）：审批后 GET=approved；completed 200 幂等；executing/failed 409。
- SP2-M08 导出过期 / 导出文件受控（F2）：confirm_token 过期 403；download_token 过期 403；
  导出文件位于受限目录、过期后清理（不滞留明文）。
- SP2-M09 下载二次鉴权：owner 下载 200；一次性失效 403；错误 token 403；未完成 409；operator/跨租户 403。
- SP2-M10 审计（F3 fail-closed）+ AUD-1（F1 语义）：写入失败 fail-closed（create/confirm / 成功审计失败均 503 且无孤儿文件、
  不执行 PII）；AUD-1 脚本语义（无 `crossborder.*` 级 UPDATE/DELETE 授权，audit_logs 仅 SELECT/INSERT）；PII 明文不泄露。
- 加固项 F6 限流：按 (org,user) 超限 → 429 rate_limited；不误伤其他用户。

真实环境 = NOT VERIFIED：真实 MySQL 8 / Redis / Celery 运行、AUD-1 的真实 MySQL 8 GRANT 执行与篡改被拒（本机无 Docker/MySQL）、
导出文件 0600 的 POSIX 权限位（Windows 不强制，见 skipif）——均如实标注，**不得据此宣称真实中间件/真实 DBA 权限已验证**。
"""
from __future__ import annotations

import json
import logging
import os
import re
import stat
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  确保所有模型注册到 Base.metadata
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

TEST_SECRET = "p2-6-003-qa-jwt-secret"
ORG_A, ORG_B = 1, 2
USER_OWNER = 7     # org A owner + org B owner（跨租户测试用）
USER_ADMIN = 8     # org A admin（他人审批用）
USER_OPERATOR = 9  # org A operator（无权限）
USER_VIEWER = 10   # org A viewer（无权限）
STORE_A, STORE_B = 101, 201

SECRET_NAME = "王小明"
SECRET_PHONE = "0912-345-678"
SECRET_ADDR = "台北市信義區某路 123 號 5 樓"
ORDER_ID = "TW-DSR-1"


# --------------------------------------------------------------------------- #
# 夹具：内存 SQLite + 合成组织/成员/店铺/PII（1:1 隔离，无跨用例残留）
# --------------------------------------------------------------------------- #
@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p2-6-003-qa-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-6-003-qa-pepper")
    monkeypatch.setenv("MEMBERSHIP_CACHE_ENABLED", "false")
    monkeypatch.setenv("PII_DSR_DOWNLOAD_TTL_SECONDS", "900")
    # 默认高阈值，避免普通用例误触限流；限流专项用例内再调低（F6）
    monkeypatch.setenv("PII_DSR_RATE_LIMIT_PER_WINDOW", "1000")
    monkeypatch.setenv("PII_DSR_RATE_LIMIT_WINDOW_SECONDS", "60")
    # 导出临时文件隔离到本用例 tmp 目录（受限目录）
    monkeypatch.setenv("PII_DSR_EXPORT_DIR", str(tmp_path))
    get_settings.cache_clear()
    # 每用例重置进程内限流计数，避免跨用例串味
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
                User(id=USER_OWNER, email="owner@a.com"),
                User(id=USER_ADMIN, email="admin@a.com"),
                User(id=USER_OPERATOR, email="op@a.com"),
                User(id=USER_VIEWER, email="viewer@a.com"),
                OrganizationMember(id=1, organization_id=ORG_A, user_id=USER_OWNER,
                                   role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_A, user_id=USER_ADMIN,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=3, organization_id=ORG_A, user_id=USER_OPERATOR,
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
                OrganizationMember(id=4, organization_id=ORG_A, user_id=USER_VIEWER,
                                   role=MemberRole.VIEWER, status=MemberStatus.ACTIVE),
                # USER_OWNER 同时是 ORG_B owner，用于跨租户（按 id / 按订单）测试
                OrganizationMember(id=5, organization_id=ORG_B, user_id=USER_OWNER,
                                   role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
                Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="SA",
                      external_store_id="sa", status=StoreStatus.ACTIVE),
                Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="SB",
                      external_store_id="sb", status=StoreStatus.ACTIVE),
            ]
        )
        s.commit()
    with Session(eng) as s:
        _seed_pii(s, ORG_A, STORE_A, ORDER_ID)
        s.commit()
    membership_cache.clear()
    yield eng
    membership_cache.clear()
    reset_rate_limit_store_for_tests(InMemoryRateLimitStore())
    eng.dispose()
    get_settings.cache_clear()


def _seed_pii(session: Session, org: int, store: int, order: str) -> OrderBuyerPII:
    now = datetime.utcnow()
    row = OrderBuyerPII(
        organization_id=org, store_id=store, external_order_id=order, region="TW",
        buyer_name=SECRET_NAME, buyer_phone=SECRET_PHONE, buyer_address=SECRET_ADDR,
        collected_at=now, retention_expire_at=now + timedelta(days=90),
    )
    session.add(row)
    session.flush()
    return row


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


# --------------------------------------------------------------------------- #
# 辅助：JWT / 请求构造 / 导出文件巡检
# --------------------------------------------------------------------------- #
def _token(org: int = ORG_A, user: int = USER_OWNER, role: str = "owner") -> str:
    now = int(time.time())
    return encode_hs256(
        {"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + 600},
        TEST_SECRET,
    )


def _hdr(org: int = ORG_A, user: int = USER_OWNER, role: str = "owner") -> dict:
    return {"Authorization": f"Bearer {_token(org, user, role)}"}


def _create_export(client, *, org=ORG_A, user=USER_OWNER, role="owner",
                   order=ORDER_ID, store=STORE_A, idem="k1"):
    headers = _hdr(org, user, role)
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return client.post(
        "/api/v1/pii/export-requests",
        json={"store_id": store, "external_order_id": order,
              "reason": "PDPA export", "scope": {"fields": ["buyer_name", "buyer_phone"]}},
        headers=headers,
    )


def _create_delete(client, *, org=ORG_A, user=USER_OWNER, role="owner",
                   order=ORDER_ID, store=STORE_A, idem="d1"):
    headers = _hdr(org, user, role)
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return client.post(
        "/api/v1/pii/deletion-requests",
        json={"store_id": store, "external_order_id": order, "reason": "PDPA erasure"},
        headers=headers,
    )


def _approve(client, approval_id: int, who: dict):
    return client.post(f"/api/v1/approvals/{approval_id}/approve",
                       json={"reason": "ok"}, headers=who)


def _confirm(client, action: str, dsr_id: int, token: str | None, who: dict):
    path = "export-requests" if action == "export" else "deletion-requests"
    payload = {} if token is None else {"confirm_token": token}
    return client.post(f"/api/v1/pii/{path}/{dsr_id}/confirm", json=payload, headers=who)


def _export_full_flow(client):
    """发起(owner) → 审批(admin) → confirm(owner 发起人) 全链路。返回 (dsr_id, confirm_response)。"""
    r = _create_export(client, idem="flow")
    assert r.status_code == 201, r.text
    body = r.json()
    dsr_id, approval_id, token = body["id"], body["approval_id"], body["confirm_token"]
    ap = _approve(client, approval_id, _hdr(ORG_A, USER_ADMIN, "admin"))
    assert ap.status_code == 200, ap.text
    c = _confirm(client, "export", dsr_id, token, _hdr(ORG_A, USER_OWNER, "owner"))
    return dsr_id, c


def _export_dir() -> str:
    return get_settings().pii_dsr_export_dir or ""


def _list_export_files() -> list[str]:
    """巡检导出目录（递归）中的普通文件——用于验证「明文受控落盘/过期清理/无孤儿」。"""
    d = _export_dir()
    if not d or not os.path.isdir(d):
        return []
    out: list[str] = []
    for root, _dirs, files in os.walk(d):
        for f in files:
            out.append(os.path.join(root, f))
    return out


# --------------------------------------------------------------------------- #
# SP2-M01 授权矩阵（未授权）
# --------------------------------------------------------------------------- #
def test_sp2_m01_no_token_401(client):
    r = client.post("/api/v1/pii/export-requests",
                    json={"store_id": STORE_A, "external_order_id": ORDER_ID, "reason": "x"})
    assert r.status_code == 401, r.text


def test_sp2_m01_owner_can_create_export_pending(client):
    r = _create_export(client, user=USER_OWNER, role="owner", idem="m01-owner")
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["action"] == "export" and b["status"] == "pending"
    assert b["organization_id"] == ORG_A and b["store_id"] == STORE_A
    assert b["approval_id"] is not None and b["has_confirm_token"] is True


def test_sp2_m01_admin_can_create_deletion_pending(client):
    r = _create_delete(client, user=USER_ADMIN, role="admin", idem="m01-admin")
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["action"] == "delete" and b["status"] == "pending"
    assert b["organization_id"] == ORG_A


def test_sp2_m01_operator_create_forbidden_403(client):
    assert _create_export(client, user=USER_OPERATOR, role="operator", idem="m01-op").status_code == 403
    assert _create_delete(client, user=USER_OPERATOR, role="operator", idem="m01-opd").status_code == 403


def test_sp2_m01_viewer_create_forbidden_403(client):
    assert _create_export(client, user=USER_VIEWER, role="viewer", idem="m01-v").status_code == 403
    assert _create_delete(client, user=USER_VIEWER, role="viewer", idem="m01-vd").status_code == 403


def test_sp2_m01_operator_confirm_forbidden_403(client):
    r = _create_export(client, idem="m01-conf")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    c = _confirm(client, "export", body["id"], body["confirm_token"],
                 _hdr(ORG_A, USER_OPERATOR, "operator"))
    assert c.status_code == 403, c.text


def test_sp2_m01_operator_read_status_allowed_but_masked(client):
    """contract §1.4：operator/viewer 读状态允许（脱敏），不返回 PII 明文。"""
    r = _create_export(client, idem="m01-read")
    dsr_id = r.json()["id"]
    g = client.get(f"/api/v1/pii/export-requests/{dsr_id}", headers=_hdr(ORG_A, USER_OPERATOR, "operator"))
    assert g.status_code == 200, g.text
    blob = g.text
    assert SECRET_NAME not in blob and SECRET_PHONE not in blob and SECRET_ADDR not in blob


# --------------------------------------------------------------------------- #
# SP2-M02 跨租户隔离（按 id 403 / 按订单 404 不泄露）
# --------------------------------------------------------------------------- #
def test_sp2_m02_cross_tenant_store_create_403(client):
    r = _create_export(client, org=ORG_B, user=USER_OWNER, role="owner", idem="m02-store")
    assert r.status_code == 403, r.text


def test_sp2_m02_cross_tenant_get_by_id_403(client):
    r = _create_export(client, idem="m02-id")
    dsr_id = r.json()["id"]
    g = client.get(f"/api/v1/pii/export-requests/{dsr_id}",
                   headers=_hdr(ORG_B, USER_OWNER, "owner"))
    assert g.status_code == 403, g.text


def test_sp2_m02_cross_tenant_order_404_no_leak(client):
    """org B 在自有 store 上查询「仅存在于 org A」的订单号 → 404（不泄露存在性）。"""
    r = _create_export(client, org=ORG_B, user=USER_OWNER, role="owner",
                       store=STORE_B, order=ORDER_ID, idem="m02-order")
    assert r.status_code == 404, r.text


# --------------------------------------------------------------------------- #
# SP2-M03 越权导出
# --------------------------------------------------------------------------- #
def test_sp2_m03_operator_export_create_forbidden(client):
    assert _create_export(client, user=USER_OPERATOR, role="operator", idem="m03-op").status_code == 403


def test_sp2_m03_viewer_export_create_forbidden(client):
    assert _create_export(client, user=USER_VIEWER, role="viewer", idem="m03-v").status_code == 403


def test_sp2_m03_operator_download_forbidden(client):
    dsr_id, c = _export_full_flow(client)
    assert c.status_code == 200, c.text
    token = c.json()["download_token"]
    d = client.get(f"/api/v1/pii/export-requests/{dsr_id}/download?token={token}",
                   headers=_hdr(ORG_A, USER_OPERATOR, "operator"))
    assert d.status_code == 403, d.text


def test_sp2_m03_cross_tenant_export_403(client):
    r = _create_export(client, org=ORG_B, user=USER_OWNER, role="owner", idem="m03-cross")
    assert r.status_code == 403, r.text


# --------------------------------------------------------------------------- #
# SP2-M04 越权删除
# --------------------------------------------------------------------------- #
def test_sp2_m04_operator_delete_create_forbidden(client):
    assert _create_delete(client, user=USER_OPERATOR, role="operator", idem="m04-op").status_code == 403


def test_sp2_m04_viewer_delete_create_forbidden(client):
    assert _create_delete(client, user=USER_VIEWER, role="viewer", idem="m04-v").status_code == 403


def test_sp2_m04_operator_delete_confirm_forbidden(client):
    r = _create_delete(client, idem="m04-conf")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    c = _confirm(client, "delete", body["id"], body["confirm_token"],
                 _hdr(ORG_A, USER_OPERATOR, "operator"))
    assert c.status_code == 403, c.text


def test_sp2_m04_cross_tenant_delete_403(client):
    r = _create_delete(client, org=ORG_B, user=USER_OWNER, role="owner", idem="m04-cross")
    assert r.status_code == 403, r.text


def test_sp2_m04_owner_delete_happy_path_purges(client, engine):
    r = _create_delete(client, idem="m04-ok")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    c = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 200, c.text
    assert c.json()["status"] == "completed"
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status == PIIStatus.PURGED
        assert row.buyer_name is None and row.buyer_phone is None and row.buyer_address is None
        acts = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert "pii.delete_requested" in acts and "pii.delete_executed" in acts


# --------------------------------------------------------------------------- #
# SP2-M05 自审批（maker-checker）+ 二次确认 token 绑定发起人（F5）
# --------------------------------------------------------------------------- #
def test_sp2_m05_self_approval_forbidden_and_audited(client, engine):
    r = _create_export(client, user=USER_OWNER, role="owner", idem="m05-self")
    body = r.json()
    ap = _approve(client, body["approval_id"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert ap.status_code == 200, ap.text
    c = _confirm(client, "export", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 403, c.text
    with Session(engine) as s:
        denied = [a for a in s.execute(select(AuditLog)).scalars() if a.action == "pii.access_denied"]
        assert denied and denied[-1].detail.get("reason") == "maker_checker_violation"


def test_sp2_m05_confirm_without_approval_403(client):
    r = _create_export(client, idem="m05-noappr")
    body = r.json()
    c = _confirm(client, "export", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 403, c.text
    assert c.json().get("code") == "approval_required"


def test_sp2_m05_other_admin_approval_allows_execution(client):
    r = _create_export(client, user=USER_OWNER, role="owner", idem="m05-other")
    body = r.json()
    ap = _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    assert ap.status_code == 200
    c = _confirm(client, "export", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 200 and c.json()["status"] == "completed"


def test_sp2_m05_delete_self_approval_forbidden(client):
    r = _create_delete(client, user=USER_OWNER, role="owner", idem="m05-dself")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_OWNER, "owner"))
    c = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 403, c.text


def test_sp2_m05_confirm_token_bound_to_initiator_rejects_other_user(client):
    """F5：confirm_token 绑定发起 user；他人（admin）持发起人 token 确认 → 被拒，DSR 未完成。"""
    r = _create_export(client, user=USER_OWNER, role="owner", idem="m05-bind")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    c = _confirm(client, "export", body["id"], body["confirm_token"], _hdr(ORG_A, USER_ADMIN, "admin"))
    assert c.status_code in (400, 403), c.text
    g = client.get(f"/api/v1/pii/export-requests/{body['id']}", headers=_hdr())
    assert g.status_code == 200 and g.json()["status"] != "completed"


# --------------------------------------------------------------------------- #
# SP2-M06 重复提交幂等
# --------------------------------------------------------------------------- #
def test_sp2_m06_repeat_create_same_idempotency_same_dsr(client):
    r1 = _create_export(client, idem="m06-same")
    r2 = _create_export(client, idem="m06-same")
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["id"] == r2.json()["id"]
    assert r2.json().get("confirm_token") is None


def test_sp2_m06_different_idempotency_new_dsr(client):
    r1 = _create_export(client, idem="m06-a")
    r2 = _create_export(client, idem="m06-b")
    assert r1.json()["id"] != r2.json()["id"]


def test_sp2_m06_repeat_delete_same_idempotency_same_dsr(client):
    r1 = _create_delete(client, idem="m06-dsame")
    r2 = _create_delete(client, idem="m06-dsame")
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["id"] == r2.json()["id"]


# --------------------------------------------------------------------------- #
# SP2-M07 重复确认 / 终态不可变 / 状态机（F4）
# --------------------------------------------------------------------------- #
def test_sp2_m07_state_machine_pending_approved_completed(client):
    """F4：create→pending；审批通过后 GET=approved；confirm 执行→completed。"""
    r = _create_export(client, idem="m07-state")
    body = r.json()
    dsr_id = body["id"]
    g0 = client.get(f"/api/v1/pii/export-requests/{dsr_id}", headers=_hdr())
    assert g0.json()["status"] == "pending"
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    g1 = client.get(f"/api/v1/pii/export-requests/{dsr_id}", headers=_hdr())
    assert g1.status_code == 200 and g1.json()["status"] == "approved", g1.text
    c = _confirm(client, "export", dsr_id, body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 200 and c.json()["status"] == "completed"


def test_sp2_m07_repeat_confirm_completed_idempotent_200(client):
    dsr_id, c1 = _export_full_flow(client)
    assert c1.status_code == 200 and c1.json()["status"] == "completed"
    c2 = _confirm(client, "export", dsr_id, "any", _hdr(ORG_A, USER_OWNER, "owner"))
    assert c2.status_code == 200
    assert c2.json()["status"] == "completed"
    assert c2.json().get("download_token") is None


def test_sp2_m07_confirm_executing_conflict_409(client, engine):
    r = _create_export(client, idem="m07-exec")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    with Session(engine) as s:
        req = s.get(PiiDsrRequest, body["id"])
        req.status = req.status.__class__.EXECUTING
        s.commit()
    c = _confirm(client, "export", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 409, c.text


def test_sp2_m07_failed_terminal_conflict_409(client, engine):
    r = _create_export(client, idem="m07-failed")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    with Session(engine) as s:
        req = s.get(PiiDsrRequest, body["id"])
        req.status = req.status.__class__.FAILED
        s.commit()
    c = _confirm(client, "export", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 409, c.text


# --------------------------------------------------------------------------- #
# SP2-M08 导出过期 / 导出文件受控（F2）
# --------------------------------------------------------------------------- #
def test_sp2_m08_expired_confirm_token_403(client, engine):
    r = _create_export(client, idem="m08-conf")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    with Session(engine) as s:
        req = s.get(PiiDsrRequest, body["id"])
        req.expires_at = datetime.utcnow() - timedelta(minutes=1)
        s.commit()
    c = _confirm(client, "export", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 403, c.text


def test_sp2_m08_expired_download_token_403(client, engine):
    dsr_id, c = _export_full_flow(client)
    assert c.status_code == 200, c.text
    token = c.json()["download_token"]
    with Session(engine) as s:
        req = s.get(PiiDsrRequest, dsr_id)
        req.download_expires_at = datetime.utcnow() - timedelta(seconds=1)
        s.commit()
    d = client.get(f"/api/v1/pii/export-requests/{dsr_id}/download?token={token}", headers=_hdr())
    assert d.status_code == 403, d.text


def test_sp2_m08_export_file_in_restricted_dir_cleaned_on_expiry(client, engine):
    """F2：导出明文写入受控目录；未下载但 download_expires_at 过期后被清理（不滞留）。"""
    dsr_id, c = _export_full_flow(client)
    assert c.status_code == 200, c.text
    files = _list_export_files()
    assert len(files) == 1, f"导出成功应有一个受控明文文件: {files}"
    exp_dir = os.path.abspath(_export_dir())
    assert os.path.abspath(exp_dir) == os.path.commonpath([os.path.abspath(files[0]), exp_dir])
    # 模拟“未下载且已过期”
    with Session(engine) as s:
        req = s.get(PiiDsrRequest, dsr_id)
        req.download_expires_at = datetime.utcnow() - timedelta(seconds=1)
        s.commit()
    token = c.json()["download_token"]
    d = client.get(f"/api/v1/pii/export-requests/{dsr_id}/download?token={token}", headers=_hdr())
    assert d.status_code == 403, d.text
    assert _list_export_files() == [], "download_expires_at 过期后必须清理导出明文文件（不滞留 PII）"


@pytest.mark.skipif(os.name != "posix",
                    reason="Windows 不强制 POSIX 模式位；导出文件 0600 = NOT VERIFIED on this platform")
def test_sp2_m08_export_file_mode_0600(client):
    _dsr_id, c = _export_full_flow(client)
    assert c.status_code == 200, c.text
    files = _list_export_files()
    assert len(files) == 1, files
    assert stat.S_IMODE(os.stat(files[0]).st_mode) == 0o600


# --------------------------------------------------------------------------- #
# SP2-M09 下载二次鉴权
# --------------------------------------------------------------------------- #
def test_sp2_m09_owner_download_once_then_invalidated(client):
    dsr_id, c = _export_full_flow(client)
    assert c.status_code == 200, c.text
    cbody = c.json()
    token = cbody["download_token"]
    assert token and cbody["download_url"]
    exp = datetime.fromisoformat(cbody["download_expires_at"])
    assert (exp - datetime.utcnow()).total_seconds() <= 900 + 5

    d = client.get(f"/api/v1/pii/export-requests/{dsr_id}/download?token={token}",
                   headers=_hdr(ORG_A, USER_OWNER, "owner"))
    assert d.status_code == 200, d.text
    data = d.json()
    assert data["buyer_name"] == SECRET_NAME and data["buyer_phone"] == SECRET_PHONE

    d2 = client.get(f"/api/v1/pii/export-requests/{dsr_id}/download?token={token}",
                    headers=_hdr(ORG_A, USER_OWNER, "owner"))
    assert d2.status_code == 403, d2.text


def test_sp2_m09_download_wrong_token_403(client):
    dsr_id, c = _export_full_flow(client)
    assert c.status_code == 200
    d = client.get(f"/api/v1/pii/export-requests/{dsr_id}/download?token=bogus", headers=_hdr())
    assert d.status_code == 403


def test_sp2_m09_download_before_confirm_conflict_409(client):
    r = _create_export(client, idem="m09-early")
    dsr_id = r.json()["id"]
    d = client.get(f"/api/v1/pii/export-requests/{dsr_id}/download?token=x", headers=_hdr())
    assert d.status_code == 409


def test_sp2_m09_cross_tenant_download_403(client):
    dsr_id, c = _export_full_flow(client)
    token = c.json()["download_token"]
    d = client.get(f"/api/v1/pii/export-requests/{dsr_id}/download?token={token}",
                   headers=_hdr(ORG_B, USER_OWNER, "owner"))
    assert d.status_code == 403, d.text


# --------------------------------------------------------------------------- #
# SP2-M10 审计（F3 fail-closed）+ AUD-1（F1 语义）+ PII 明文泄露
# --------------------------------------------------------------------------- #
def test_sp2_m10_audit_failure_failclosed_on_create(client, engine, monkeypatch):
    def _boom(self, *a, **k):
        raise RuntimeError("audit db down")

    monkeypatch.setattr(AuditService, "record", _boom)
    r = _create_export(client, idem="m10-auditfail")
    assert r.status_code == 503, r.text
    assert r.json().get("code") == "audit_failed"
    with Session(engine) as s:
        assert s.execute(select(PiiDsrRequest)).scalars().all() == []


def test_sp2_m10_audit_failure_failclosed_on_confirm_no_execute(client, engine, monkeypatch):
    r = _create_export(client, idem="m10-auditfail2")
    body = r.json()
    dsr_id = body["id"]
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    def _boom(self, *a, **k):
        raise RuntimeError("audit db down")

    monkeypatch.setattr(AuditService, "record", _boom)
    c = _confirm(client, "export", dsr_id, body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 503, c.text
    assert c.json().get("code") == "audit_failed"
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.buyer_name == SECRET_NAME
        assert s.get(PiiDsrRequest, dsr_id).status.value != "completed"


def test_sp2_m10_success_audit_failure_no_orphan_failclosed(client, engine, monkeypatch):
    """F3：成功审计（export_executed）失败 → 503 fail-closed，且不留下孤儿明文文件、不执行导出。"""
    r = _create_export(client, idem="m10-f3")
    body = r.json()
    dsr_id = body["id"]
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    real_record = AuditService.record

    def _selective(self, action, *a, **k):
        if action in ("pii.export_executed", "pii.delete_executed"):
            raise RuntimeError("success audit down")
        return real_record(self, action, *a, **k)

    monkeypatch.setattr(AuditService, "record", _selective)
    c = _confirm(client, "export", dsr_id, body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 503, c.text
    assert c.json().get("code") == "audit_failed"
    # 无孤儿明文文件（明文持久化前失败 或 失败即删）
    assert _list_export_files() == [], "成功审计失败不得残留孤儿明文文件"
    # 未执行导出（PII 未外泄、DSR 未 completed）
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.buyer_name == SECRET_NAME
        assert s.get(PiiDsrRequest, dsr_id).status.value != "completed"


def test_sp2_m10_aud1_grant_script_semantics():
    """F1 语义断言：AUD-1 脚本不得对 `crossborder.*` 库级授予 UPDATE/DELETE；
    audit_logs 仅 SELECT/INSERT；迁移/运行账号分离；准确表述 DBA 可篡改。
    真实 MySQL 8 GRANT 执行/篡改被拒 = NOT VERIFIED（本机无 Docker/MySQL）。
    """
    path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "backend", "alembic", "audit_grants.sql")
    )
    assert os.path.exists(path), f"AUD-1 脚本缺失: {path}"
    with open(path, encoding="utf-8") as fh:
        sql = fh.read()
    lines = [ln.strip() for ln in sql.splitlines()]

    # (1) 禁止任何对 `crossborder`.* 的库级 UPDATE/DELETE 授权
    for ln in lines:
        if not ln.upper().startswith("GRANT"):
            continue
        if re.search(r"`?crossborder`?\s*\.\s*\*", ln):
            up = ln.upper()
            assert "UPDATE" not in up and "DELETE" not in up, f"库级 UPDATE/DELETE 授权违规: {ln}"

    # (2) audit_logs 授权仅 SELECT/INSERT（无 UPDATE/DELETE）
    audit_grant_lines = [ln for ln in lines if ln.upper().startswith("GRANT") and "audit_logs" in ln]
    assert audit_grant_lines, "缺少 audit_logs 授权行"
    for g in audit_grant_lines:
        up = g.upper()
        assert "SELECT" in up and "INSERT" in up, f"audit_logs 应授予 SELECT,INSERT: {g}"
        assert "UPDATE" not in up and "DELETE" not in up, f"audit_logs 不得授予 UPDATE/DELETE: {g}"

    # (3) 迁移账号 / 运行账号分离
    assert "crossborder_app" in sql and "crossborder_migrator" in sql

    # (4) 准确表述：DBA 仍可篡改（不宣称管理员无法篡改）
    assert "DBA" in sql and ("不防止 DBA" in sql or "更高权限" in sql or "仍可篡改" in sql)


def test_sp2_m10_audit_service_no_mutation_api():
    """应用层无篡改审计入口：AuditService 仅提供 record（append），无 update/delete。"""
    for forbidden in ("update", "delete", "remove", "purge", "truncate"):
        assert not hasattr(AuditService, forbidden), f"AuditService 不应暴露 {forbidden}"


def test_sp2_m10_no_pii_plaintext_in_responses_audit_result_logs(client, engine, caplog):
    caplog.set_level(logging.DEBUG)

    r = _create_export(client, idem="m10-nopii")
    body = r.json()
    dsr_id = body["id"]
    assert SECRET_NAME not in r.text and SECRET_PHONE not in r.text and SECRET_ADDR not in r.text

    g = client.get(f"/api/v1/pii/export-requests/{dsr_id}", headers=_hdr())
    assert g.status_code == 200
    assert SECRET_NAME not in g.text and SECRET_PHONE not in g.text and SECRET_ADDR not in g.text

    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    c = _confirm(client, "export", dsr_id, body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 200, c.text
    assert SECRET_NAME not in c.text and SECRET_PHONE not in c.text and SECRET_ADDR not in c.text

    with Session(engine) as s:
        audit_blob = json.dumps([a.detail for a in s.execute(select(AuditLog)).scalars()],
                                ensure_ascii=False)
        assert SECRET_NAME not in audit_blob
        assert SECRET_PHONE not in audit_blob
        assert SECRET_ADDR not in audit_blob
        result_blob = json.dumps(s.get(PiiDsrRequest, dsr_id).result, ensure_ascii=False)
        assert SECRET_NAME not in result_blob
        assert SECRET_PHONE not in result_blob
        assert SECRET_ADDR not in result_blob

    assert SECRET_NAME not in caplog.text
    assert SECRET_PHONE not in caplog.text
    assert SECRET_ADDR not in caplog.text


def test_sp2_m10_download_audit_written_once(client, engine):
    dsr_id, c = _export_full_flow(client)
    token = c.json()["download_token"]
    d = client.get(f"/api/v1/pii/export-requests/{dsr_id}/download?token={token}", headers=_hdr())
    assert d.status_code == 200, d.text
    with Session(engine) as s:
        acts = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert acts.count("pii.export_downloaded") == 1
        assert "pii.export_executed" in acts


# --------------------------------------------------------------------------- #
# 加固项 F6：按 (org,user) 限流 → 429
# --------------------------------------------------------------------------- #
def test_sp2_f6_rate_limit_429_per_org_user(client, monkeypatch):
    monkeypatch.setenv("PII_DSR_RATE_LIMIT_PER_WINDOW", "3")
    monkeypatch.setenv("PII_DSR_RATE_LIMIT_WINDOW_SECONDS", "60")
    get_settings.cache_clear()
    reset_rate_limit_store_for_tests(InMemoryRateLimitStore())

    codes = [_create_export(client, user=USER_OWNER, role="owner", idem=f"rl{i}").status_code
             for i in range(5)]
    assert 429 in codes, f"同一 (org,user) 超阈值应出现 429 rate_limited，实际：{codes}"
    limited = client.post(
        "/api/v1/pii/export-requests",
        json={"store_id": STORE_A, "external_order_id": ORDER_ID, "reason": "x"},
        headers={**_hdr(ORG_A, USER_OWNER, "owner"), "Idempotency-Key": "rl-x"},
    )
    assert limited.status_code == 429
    assert limited.json().get("code") == "rate_limited"
    # 不误伤其他用户（不同 key）
    other = _create_export(client, user=USER_ADMIN, role="admin", idem="rl-other")
    assert other.status_code == 201, other.text


# --------------------------------------------------------------------------- #
# 加固 N1：删除审计顺序（started/executed/failed 区分）+ 审计失败不返成功 + 重复/终态
# --------------------------------------------------------------------------- #
def test_sp2_n1_delete_audit_started_then_executed(client, engine):
    r = _create_delete(client, idem="n1-ok")
    assert r.status_code == 201, r.text
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    c = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 200 and c.json()["status"] == "completed"
    with Session(engine) as s:
        acts = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert "pii.delete_started" in acts and "pii.delete_executed" in acts
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status == PIIStatus.PURGED


def test_sp2_n1_delete_failure_no_executed(client, engine, monkeypatch):
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="n1-fail")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    def _boom(self, *a, **k):
        raise RuntimeError("delete down")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _boom)
    c = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 400, c.text
    with Session(engine) as s:
        acts = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert "pii.delete_started" in acts and "pii.delete_failed" in acts
        assert "pii.delete_executed" not in acts
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status != PIIStatus.PURGED
        assert s.get(PiiDsrRequest, body["id"]).status.value == "failed"


def test_sp2_n1_delete_success_audit_failure_failclosed(client, engine, monkeypatch):
    r = _create_delete(client, idem="n1-auditfail")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    orig = AuditService.record

    def _sel(self, action, *a, **k):
        if action == "pii.delete_executed":
            raise RuntimeError("audit down")
        return orig(self, action, *a, **k)

    monkeypatch.setattr(AuditService, "record", _sel)
    c = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 503 and c.json()["code"] == "audit_failed"
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status != PIIStatus.PURGED and row.buyer_name is not None
        assert s.get(PiiDsrRequest, body["id"]).status.value != "completed"


def test_sp2_n1_delete_repeat_and_terminal_immutable(client, engine):
    r = _create_delete(client, idem="n1-rep")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    c1 = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c1.status_code == 200 and c1.json()["status"] == "completed"
    c2 = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c2.status_code == 200 and c2.json()["status"] == "completed"
    with Session(engine) as s:
        req = s.get(PiiDsrRequest, body["id"])
        req.status = req.status.__class__.FAILED
        s.commit()
    c3 = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c3.status_code == 409, c3.text


# --------------------------------------------------------------------------- #
# OBS-1（P2.6-005）删除流程事务一致性矩阵（8 类）
#   - 删除前异常 / flush 后异常 / 删除后审计失败 / 删除失败状态一致性
#   - 重复幂等 / 跨租户拒绝 / 未审批拒绝 / N1 回归（成功 + 失败）
#   独立复核 P2.6-005 整改：绝不在 delete_subject_pii 已 flush 部分变更后先 commit 再抛错；
#   异常先 rollback（丢弃部分删除），再在独立事务置 FAILED + 记 delete_failed（fail-closed）。
#   真实 MySQL8/Redis = NOT VERIFIED（内存 SQLite）。
# --------------------------------------------------------------------------- #
def _audit_actions(session: Session) -> list[str]:
    return [a.action for a in session.execute(select(AuditLog)).scalars()]


def test_obs1_delete_pre_delete_exception_no_partial(client, engine, monkeypatch):
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="obs1-pre")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    def _boom(self, *a, **k):
        raise RuntimeError("delete backend down before mutation")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _boom)
    c = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 400, c.text
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status != PIIStatus.PURGED and row.buyer_name == SECRET_NAME
        assert s.get(PiiDsrRequest, body["id"]).status.value == "failed"
        acts = _audit_actions(s)
        assert "pii.delete_started" in acts and "pii.delete_failed" in acts
        assert "pii.delete_executed" not in acts


def test_obs1_delete_flush_then_exception_rolls_back_partial(client, engine, monkeypatch):
    """OBS-1 核心：部分删除已 flush 后抛错 -> 必须回滚（PII 恢复），绝不 commit 部分删除。"""
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="obs1-flush")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    def _partial_then_boom(self, store_id, external_order_id):
        obj = self.repo.get_by_order(store_id, external_order_id)
        obj.buyer_name = None
        obj.buyer_phone = None
        obj.buyer_address = None
        obj.status = PIIStatus.PURGED
        self.session.flush()
        raise RuntimeError("delete backend down after partial flush")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _partial_then_boom)
    c = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 400, c.text
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status != PIIStatus.PURGED, "OBS-1：不得 commit 部分删除"
        assert row.buyer_name == SECRET_NAME and row.buyer_phone == SECRET_PHONE
        assert row.buyer_address == SECRET_ADDR
        assert s.get(PiiDsrRequest, body["id"]).status.value == "failed"
        acts = _audit_actions(s)
        assert "pii.delete_started" in acts and "pii.delete_failed" in acts
        assert "pii.delete_executed" not in acts


def test_obs1_delete_executed_audit_failure_failclosed(client, engine, monkeypatch):
    r = _create_delete(client, idem="obs1-execaudit")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    orig = AuditService.record

    def _sel(self, action, *a, **k):
        if action == "pii.delete_executed":
            raise RuntimeError("audit down on delete executed")
        return orig(self, action, *a, **k)

    monkeypatch.setattr(AuditService, "record", _sel)
    c = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 503 and c.json()["code"] == "audit_failed"
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status != PIIStatus.PURGED and row.buyer_name == SECRET_NAME
        assert s.get(PiiDsrRequest, body["id"]).status.value != "completed"


def test_obs1_delete_failure_state_consistency(client, engine, monkeypatch):
    import json as _json
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="obs1-consistency")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    def _boom(self, *a, **k):
        raise RuntimeError("delete down")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _boom)
    c = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 400, c.text
    with Session(engine) as s:
        req = s.get(PiiDsrRequest, body["id"])
        assert req.status.value == "failed" and req.completed_at is None
        assert req.result and req.result.get("error") == "RuntimeError"
        blob = _json.dumps(req.result, ensure_ascii=False)
        assert SECRET_NAME not in blob and SECRET_PHONE not in blob and SECRET_ADDR not in blob


def test_obs1_delete_repeat_confirm_idempotent(client, engine):
    r = _create_delete(client, idem="obs1-repeat")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    c1 = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c1.status_code == 200 and c1.json()["status"] == "completed"
    c2 = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c2.status_code == 200 and c2.json()["status"] == "completed"
    with Session(engine) as s:
        assert _audit_actions(s).count("pii.delete_executed") == 1


def test_obs1_delete_cross_tenant_rejected(client):
    r = _create_delete(client, idem="obs1-cross-src")
    dsr_id = r.json()["id"]
    g = client.get(f"/api/v1/pii/deletion-requests/{dsr_id}",
                   headers=_hdr(ORG_B, USER_OWNER, "owner"))
    assert g.status_code == 403, g.text
    r2 = _create_delete(client, org=ORG_B, user=USER_OWNER, role="owner",
                        store=STORE_A, idem="obs1-cross")
    assert r2.status_code == 403, r2.text


def test_obs1_delete_without_approval_rejected(client, engine):
    r = _create_delete(client, idem="obs1-noappr")
    body = r.json()
    c = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 403, c.text
    assert c.json().get("code") == "approval_required"
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status != PIIStatus.PURGED
        assert s.get(PiiDsrRequest, body["id"]).status.value != "completed"


def test_obs1_n1_success_order(client, engine):
    r = _create_delete(client, idem="obs1-n1-ok")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))
    c = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 200 and c.json()["status"] == "completed"
    with Session(engine) as s:
        acts = _audit_actions(s)
        assert "pii.delete_started" in acts and "pii.delete_executed" in acts
        assert acts.index("pii.delete_started") < acts.index("pii.delete_executed")
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status == PIIStatus.PURGED


def test_obs1_n1_failure_order(client, engine, monkeypatch):
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="obs1-n1-fail")
    body = r.json()
    _approve(client, body["approval_id"], _hdr(ORG_A, USER_ADMIN, "admin"))

    def _boom(self, *a, **k):
        raise RuntimeError("delete down")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _boom)
    c = _confirm(client, "delete", body["id"], body["confirm_token"], _hdr(ORG_A, USER_OWNER, "owner"))
    assert c.status_code == 400, c.text
    with Session(engine) as s:
        acts = _audit_actions(s)
        assert "pii.delete_started" in acts and "pii.delete_failed" in acts
        assert "pii.delete_executed" not in acts
        assert acts.index("pii.delete_started") < acts.index("pii.delete_failed")
