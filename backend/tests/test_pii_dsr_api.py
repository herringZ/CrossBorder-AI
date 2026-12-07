"""P2.6-003 SEC-P2：PII 导出/删除受控 API + AUD-1 审计防篡改测试（合成数据，内存 SQLite）。

覆盖（对应验收 1-8 与契约 §1.5/§1.6/§1.8）：
- 端点存在 + org+store 校验（跨租户 403、店铺不存在 404）
- maker-checker：申请人==审批人 -> 403 + 写 pii.access_denied
- 幂等：重复提交返回同一 DSR；重复 confirm 对 completed 幂等、对 executing 409
- 导出：短时有效（≤15min）+ 下载重新鉴权 + 一次性失效（二次下载拒绝）
- 审计失败 fail-closed：返回 503 audit_failed 且不执行 PII 操作
- PII 明文不出现在序列化/审计/结果/错误信息
- AUD-1 静态断言：审计表 GRANT 脚本存在且仅含 SELECT/INSERT
真实 MySQL8 / Redis = NOT VERIFIED（本机无 Docker）。
"""
from __future__ import annotations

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

TEST_SECRET = "unit-test-jwt-secret-please-change"
ORG_A, ORG_B = 1, 2
USER_A_OWNER = 7       # org A owner（发起+可能审批）
USER_A_ADMIN = 8       # org A admin（他人审批）
USER_A_OPERATOR = 9    # org A operator（无权限）
STORE_A, STORE_B = 101, 201

SECRET_NAME = "王小明"
SECRET_PHONE = "0912-345-678"
SECRET_ADDR = "台北市信義區某路 123 號 5 樓"
ORDER_ID = "TW-DSR-1"


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p26-003-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p26-003-pepper")
    monkeypatch.setenv("PII_DSR_DOWNLOAD_TTL_SECONDS", "900")
    get_settings.cache_clear()

    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all([
            Organization(id=ORG_A, name="Org A", slug="org-a"),
            Organization(id=ORG_B, name="Org B", slug="org-b"),
            User(id=USER_A_OWNER, email="owner@a.com"),
            User(id=USER_A_ADMIN, email="admin@a.com"),
            User(id=USER_A_OPERATOR, email="op@a.com"),
            OrganizationMember(id=1, organization_id=ORG_A, user_id=USER_A_OWNER,
                               role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
            OrganizationMember(id=2, organization_id=ORG_A, user_id=USER_A_ADMIN,
                               role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            OrganizationMember(id=3, organization_id=ORG_A, user_id=USER_A_OPERATOR,
                               role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
            # USER_A_OWNER 也是 ORG_B 成员，用于跨租户访问测试
            OrganizationMember(id=4, organization_id=ORG_B, user_id=USER_A_OWNER,
                               role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
            Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="SA",
                  external_store_id="sa", status=StoreStatus.ACTIVE),
            Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="SB",
                  external_store_id="sb", status=StoreStatus.ACTIVE),
        ])
        s.commit()
    with Session(eng) as s:
        _seed_pii(s, ORG_A, STORE_A, ORDER_ID)
        s.commit()
    membership_cache.clear()
    # 起始重置限流计数
    from app.services import rate_limit as _rl_start
    _rl_start.reset_rate_limit_store_for_tests(None)
    _rl_start._default_memory_store.reset()
    yield eng
    membership_cache.clear()
    # 重置限流计数，避免跨测试累积导致误触 429
    from app.services import rate_limit as _rl
    _rl.reset_rate_limit_store_for_tests(None)
    _rl._default_memory_store.reset()
    eng.dispose()
    get_settings.cache_clear()


def _seed_pii(session: Session, org: int, store: int, order: str) -> OrderBuyerPII:
    from datetime import datetime, timedelta
    row = OrderBuyerPII(
        organization_id=org, store_id=store, external_order_id=order, region="TW",
        buyer_name=SECRET_NAME, buyer_phone=SECRET_PHONE, buyer_address=SECRET_ADDR,
        collected_at=datetime.utcnow(), retention_expire_at=datetime.utcnow() + timedelta(days=90),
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


def token(org: int = ORG_A, user: int = USER_A_OWNER, role: str = "owner") -> str:
    now = int(time.time())
    return encode_hs256(
        {"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + 600}, TEST_SECRET
    )


def hdr(org: int = ORG_A, user: int = USER_A_OWNER, role: str = "owner") -> dict:
    return {"Authorization": f"Bearer {token(org, user, role)}"}


def _ctx(org: int = ORG_A, user: int = USER_A_OWNER, role: str = "owner"):
    from app.security.tenant import TenantContext
    return TenantContext(organization_id=org, user_id=user, role=role)


def _create_export(client, order=ORDER_ID, store=STORE_A, idem="k1", who=None):
    who = who or hdr()
    return client.post(
        "/api/v1/pii/export-requests",
        json={"store_id": store, "external_order_id": order,
              "reason": "PDPA export request", "scope": {"fields": ["buyer_name", "buyer_phone"]}},
        headers={**who, "Idempotency-Key": idem},
    )


def _approve(client, approval_id: int, who):
    return client.post(
        f"/api/v1/approvals/{approval_id}/approve", json={"reason": "ok"}, headers=who
    )


# --------------------------------------------------------------------------- #
# 1) 端点 + org/store 校验
# --------------------------------------------------------------------------- #
def test_create_export_request_success(client) -> None:
    r = _create_export(client)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["action"] == "export"
    assert body["status"] == "pending"
    assert body["organization_id"] == ORG_A
    assert body["store_id"] == STORE_A
    assert body["approval_id"] is not None
    assert body["confirm_token"]  # 首次签发
    assert body["has_confirm_token"] is True


def test_create_cross_tenant_store_403(client) -> None:
    # orgB 身份访问 orgA 的 store -> 403（按 id）
    r = client.post(
        "/api/v1/pii/export-requests",
        json={"store_id": STORE_A, "external_order_id": ORDER_ID, "reason": "x"},
        headers={**hdr(ORG_B, USER_A_OWNER), "Idempotency-Key": "cross"},
    )
    assert r.status_code == 403, r.text


def test_create_operator_forbidden_403(client) -> None:
    r = client.post(
        "/api/v1/pii/export-requests",
        json={"store_id": STORE_A, "external_order_id": ORDER_ID, "reason": "x"},
        headers={**hdr(ORG_A, USER_A_OPERATOR, "operator"), "Idempotency-Key": "op"},
    )
    assert r.status_code == 403, r.text


def test_create_missing_order_404(client) -> None:
    r = _create_export(client, order="NO-SUCH-ORDER", idem="miss")
    assert r.status_code == 404, r.text


def test_get_status_masked_no_pii(client) -> None:
    r = _create_export(client, idem="g1")
    dsr_id = r.json()["id"]
    g = client.get(f"/api/v1/pii/export-requests/{dsr_id}", headers=hdr())
    assert g.status_code == 200
    blob = g.text
    assert SECRET_NAME not in blob and SECRET_PHONE not in blob and SECRET_ADDR not in blob


# --------------------------------------------------------------------------- #
# 2) maker-checker：申请人==审批人 -> 403 + 审计
# --------------------------------------------------------------------------- #
def test_maker_checker_violation_403(client) -> None:
    r = _create_export(client, idem="mc1")
    body = r.json()
    approval_id = body["approval_id"]
    confirm_token = body["confirm_token"]
    dsr_id = body["id"]

    # 同一 owner 审批自己的请求
    ap = _approve(client, approval_id, hdr(ORG_A, USER_A_OWNER, "owner"))
    assert ap.status_code == 200, ap.text

    # confirm 应被 maker-checker 拒绝
    c = client.post(
        f"/api/v1/pii/export-requests/{dsr_id}/confirm",
        json={"confirm_token": confirm_token}, headers=hdr(ORG_A, USER_A_OWNER, "owner"),
    )
    assert c.status_code == 403, c.text


def test_maker_checker_writes_audit(client, engine) -> None:
    r = _create_export(client, idem="mc2", order=ORDER_ID)
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_OWNER, "owner"))
    client.post(
        f"/api/v1/pii/export-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(ORG_A, USER_A_OWNER, "owner"),
    )
    with Session(engine) as s:
        denied = [a for a in s.execute(select(AuditLog)).scalars()
                  if a.action == "pii.access_denied"]
        assert denied and denied[-1].detail.get("reason") == "maker_checker_violation"


# --------------------------------------------------------------------------- #
# 3) 导出全链路（他人审批）+ 下载一次性 + 明文仅下载可见
# --------------------------------------------------------------------------- #
def test_export_flow_download_once(client, engine) -> None:
    r = _create_export(client, idem="flow1")
    body = r.json()
    dsr_id, approval_id, confirm_token = body["id"], body["approval_id"], body["confirm_token"]

    # 他人（admin）审批
    ap = _approve(client, approval_id, hdr(ORG_A, USER_A_ADMIN, "admin"))
    assert ap.status_code == 200, ap.text

    # 发起人 confirm 执行导出
    c = client.post(
        f"/api/v1/pii/export-requests/{dsr_id}/confirm",
        json={"confirm_token": confirm_token}, headers=hdr(ORG_A, USER_A_OWNER, "owner"),
    )
    assert c.status_code == 200, c.text
    cbody = c.json()
    assert cbody["status"] == "completed"
    download_token = cbody["download_token"]
    assert download_token and cbody["download_url"]
    assert cbody["download_expires_at"] is not None

    # 短时有效（≤15min）：download_expires_at - now <= 900s
    from datetime import datetime
    exp = datetime.fromisoformat(cbody["download_expires_at"])
    assert (exp - datetime.utcnow()).total_seconds() <= 900 + 5

    # 下载（明文仅在受控下载可见）
    d = client.get(
        f"/api/v1/pii/export-requests/{dsr_id}/download?token={download_token}", headers=hdr()
    )
    assert d.status_code == 200, d.text
    data = d.json()
    assert data["buyer_name"] == SECRET_NAME
    assert data["buyer_phone"] == SECRET_PHONE

    # 一次性失效：二次下载拒绝
    d2 = client.get(
        f"/api/v1/pii/export-requests/{dsr_id}/download?token={download_token}", headers=hdr()
    )
    assert d2.status_code == 403

    # 审计 export_downloaded 存在且不含明文
    with Session(engine) as s:
        acts = [a for a in s.execute(select(AuditLog)).scalars()]
        assert any(a.action == "pii.export_downloaded" for a in acts)
        assert any(a.action == "pii.export_executed" for a in acts)
        # 结果摘要不含明文
        req = s.get(PiiDsrRequest, dsr_id)
        import json as _json
        assert SECRET_NAME not in _json.dumps(req.result, ensure_ascii=False)
        assert SECRET_PHONE not in _json.dumps(req.result, ensure_ascii=False)


def test_download_rejected_before_confirm(client) -> None:
    r = _create_export(client, idem="early")
    dsr_id = r.json()["id"]
    d = client.get(f"/api/v1/pii/export-requests/{dsr_id}/download?token=whatever", headers=hdr())
    assert d.status_code == 409


def test_download_wrong_token_403(client) -> None:
    r = _create_export(client, idem="wrongtok")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    c = client.post(
        f"/api/v1/pii/export-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 200
    d = client.get(
        f"/api/v1/pii/export-requests/{body['id']}/download?token=bogus", headers=hdr()
    )
    assert d.status_code == 403


# --------------------------------------------------------------------------- #
# 4) 幂等：重复提交同一 DSR；重复 confirm 对 completed 幂等
# --------------------------------------------------------------------------- #
def test_idempotent_create_returns_same(client) -> None:
    r1 = _create_export(client, idem="idem-same")
    r2 = _create_export(client, idem="idem-same")
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["id"] == r2.json()["id"]
    # 第二次不再签发新 token 明文
    assert r2.json().get("confirm_token") is None


def test_repeat_confirm_completed_idempotent(client) -> None:
    r = _create_export(client, idem="idem-conf")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    c1 = client.post(
        f"/api/v1/pii/export-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c1.status_code == 200 and c1.json()["status"] == "completed"
    # 重复 confirm：completed -> 200 幂等（不再执行/不再签发 download token）
    c2 = client.post(
        f"/api/v1/pii/export-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c2.status_code == 200
    assert c2.json()["status"] == "completed"
    assert c2.json().get("download_token") is None


def test_confirm_executing_conflict_409(client, engine) -> None:
    r = _create_export(client, idem="exec")
    body = r.json()
    dsr_id = body["id"]
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    # 人为置 executing
    with Session(engine) as s:
        req = s.get(PiiDsrRequest, dsr_id)
        req.status = req.status.__class__.EXECUTING
        s.commit()
    c = client.post(
        f"/api/v1/pii/export-requests/{dsr_id}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 409, c.text


def test_confirm_without_approval_403(client) -> None:
    r = _create_export(client, idem="noappr")
    body = r.json()
    # 未审批直接 confirm -> ApprovalGuard 拒绝 403
    c = client.post(
        f"/api/v1/pii/export-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 403, c.text


def test_confirm_wrong_token_403(client) -> None:
    r = _create_export(client, idem="badtok")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    c = client.post(
        f"/api/v1/pii/export-requests/{body['id']}/confirm",
        json={"confirm_token": "wrong-token"}, headers=hdr(),
    )
    assert c.status_code == 403, c.text


# --------------------------------------------------------------------------- #
# 5) 审计失败 fail-closed：503 audit_failed 且不执行 PII 操作
# --------------------------------------------------------------------------- #
def test_audit_failure_failclosed_on_create(client, engine, monkeypatch) -> None:
    def _boom(self, *a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(AuditService, "record", _boom)
    r = _create_export(client, idem="auditfail")
    assert r.status_code == 503, r.text
    assert r.json()["code"] == "audit_failed"
    # 不执行 PII 操作：没有创建 DSR 请求
    with Session(engine) as s:
        assert s.execute(select(PiiDsrRequest)).scalars().all() == []


def test_audit_failure_failclosed_on_confirm_no_execute(client, engine, monkeypatch) -> None:
    # 先正常发起 + 审批
    r = _create_export(client, idem="auditfail2")
    body = r.json()
    dsr_id = body["id"]
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))

    def _boom(self, *a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(AuditService, "record", _boom)
    c = client.post(
        f"/api/v1/pii/export-requests/{dsr_id}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 503, c.text
    # 未执行删除/导出：PII 明文仍在，状态未 completed
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.buyer_name == SECRET_NAME
        assert s.get(PiiDsrRequest, dsr_id).status.value != "completed"


# --------------------------------------------------------------------------- #
# 6) 删除链路 + PURGED
# --------------------------------------------------------------------------- #
def test_deletion_flow(client, engine) -> None:
    r = client.post(
        "/api/v1/pii/deletion-requests",
        json={"store_id": STORE_A, "external_order_id": ORDER_ID, "reason": "PDPA erasure"},
        headers={**hdr(), "Idempotency-Key": "del1"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["action"] == "delete"
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    c = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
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
# 7) PII 明文不泄露（响应/审计 detail）
# --------------------------------------------------------------------------- #
def test_no_pii_plaintext_in_audit_detail(client, engine) -> None:
    import json as _json
    r = _create_export(client, idem="nopii")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    client.post(
        f"/api/v1/pii/export-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    with Session(engine) as s:
        blob = _json.dumps([a.detail for a in s.execute(select(AuditLog)).scalars()],
                           ensure_ascii=False)
        assert SECRET_NAME not in blob
        assert SECRET_PHONE not in blob
        assert SECRET_ADDR not in blob


# --------------------------------------------------------------------------- #
# 8) AUD-1：审计表 GRANT 脚本语义（F1）—— 逐表最小授权，无库级 UPDATE/DELETE
# --------------------------------------------------------------------------- #
def test_audit_grant_script_semantics() -> None:
    import os
    import re

    path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "alembic", "audit_grants.sql")
    )
    assert os.path.exists(path)
    with open(path, encoding="utf-8") as fh:
        sql = fh.read()

    # 去掉 SQL 注释（-- 到行尾），只对有效语句做语义断言
    code_lines = []
    for line in sql.splitlines():
        stripped = line.split("--", 1)[0].strip()
        if stripped:
            code_lines.append(stripped)
    code = "\n".join(code_lines).upper()

    # F1a：绝不出现对库级的 `crossborder`.* 授权 UPDATE/DELETE
    assert not re.search(r"GRANT[^;]*\b(?:UPDATE|DELETE)\b[^;]*ON\s+`CROSSBORDER`\.\*", code), (
        "禁止库级 UPDATE/DELETE 授权（MySQL 权限跨级叠加，表级 REVOKE 无法撤销）"
    )
    # 库级通配授权应不存在（任何库级 `crossborder`.* 授权都不允许，避免叠加）
    assert not re.search(r"ON\s+`CROSSBORDER`\.\*", code), "不应有库级 `crossborder`.* 授权"

    # F1b：audit_logs 的授权语句仅含 SELECT 与 INSERT，绝不含 UPDATE/DELETE
    #   提取针对 audit_logs 的 GRANT/REVOKE 行
    grant_audit = [
        ln for ln in code_lines
        if "AUDIT_LOGS" in ln.upper() and ln.upper().startswith("GRANT")
    ]
    assert grant_audit, "必须存在针对 audit_logs 的 GRANT"
    for ln in grant_audit:
        u = ln.upper()
        assert "SELECT" in u and "INSERT" in u, f"audit_logs 授权缺少 SELECT/INSERT: {ln}"
        assert not re.search(r"\bUPDATE\b", u), f"audit_logs 不得授予 UPDATE: {ln}"
        assert not re.search(r"\bDELETE\b", u), f"audit_logs 不得授予 DELETE: {ln}"

    # F1c：逐表最小授权（存在对具体业务表的表级 GRANT，而非依赖库级）
    assert re.search(r"ON\s+`CROSSBORDER`\.`STORES`", code), "应为逐表授权（stores）"

    # F1d：迁移/运行账号分离 + 准确表述（DBA 可篡改）
    assert "crossborder_migrator" in sql.lower()
    assert "crossborder_app" in sql.lower()
    assert "DBA" in sql


# --------------------------------------------------------------------------- #
# 9) F4：DSR 状态反映 approved（pending -> approved -> executing -> completed）
# --------------------------------------------------------------------------- #
def test_status_reflects_approved_after_approval(client) -> None:
    r = _create_export(client, idem="f4-status")
    body = r.json()
    dsr_id = body["id"]
    # 审批前 pending
    g0 = client.get(f"/api/v1/pii/export-requests/{dsr_id}", headers=hdr())
    assert g0.json()["status"] == "pending"
    # 他人审批
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    # 审批后 GET 反映 approved
    g1 = client.get(f"/api/v1/pii/export-requests/{dsr_id}", headers=hdr())
    assert g1.json()["status"] == "approved"
    # confirm 执行后 completed
    c = client.post(
        f"/api/v1/pii/export-requests/{dsr_id}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 200 and c.json()["status"] == "completed"


# --------------------------------------------------------------------------- #
# 10) F5：confirm_token 绑定发起 user，他人使用被拒
# --------------------------------------------------------------------------- #
def test_confirm_token_bound_to_requester(client) -> None:
    # owner(7) 发起，admin(8) 审批
    r = _create_export(client, idem="f5-bind", who=hdr(ORG_A, USER_A_OWNER, "owner"))
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    # 他人（admin 8）使用 owner 的 confirm_token 应被拒（令牌与发起人不匹配）
    c = client.post(
        f"/api/v1/pii/export-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]},
        headers=hdr(ORG_A, USER_A_ADMIN, "admin"),
    )
    assert c.status_code == 403, c.text


# --------------------------------------------------------------------------- #
# 11) F3 + F2：成功审计失败 -> fail-closed 503 且无孤儿文件；文件 0600
# --------------------------------------------------------------------------- #
def test_success_audit_failure_no_orphan_file(client, engine, monkeypatch) -> None:
    r = _create_export(client, idem="f3-orphan")
    body = r.json()
    dsr_id = body["id"]
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))

    # 仅让成功审计 pii.export_executed 抛错（其它审计正常），验证「成功后审计失败删文件」
    orig_record = AuditService.record

    def _selective(self, action, *a, **k):
        if action == "pii.export_executed":
            raise RuntimeError("audit down on success")
        return orig_record(self, action, *a, **k)

    monkeypatch.setattr(AuditService, "record", _selective)

    c = client.post(
        f"/api/v1/pii/export-requests/{dsr_id}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    # fail-closed：审计失败 -> 503 audit_failed（不返回成功/不签发下载令牌）
    assert c.status_code == 503, c.text
    assert c.json()["code"] == "audit_failed"

    # 无孤儿文件：受限目录中不应存在该 DSR 的导出文件
    from app.services.pii_dsr_service import PiiDsrService
    with Session(engine) as s:
        svc = PiiDsrService(s, _ctx(ORG_A, USER_A_OWNER))
        req = s.get(PiiDsrRequest, dsr_id)
        path = svc._export_file_path(req)
        assert not __import__("os").path.exists(path), "审计失败后不应残留孤儿明文文件"
        # 状态未 completed
        assert req.status.value != "completed"


def test_export_file_restricted_permissions(client) -> None:
    import os
    import stat as stat_mod
    import tempfile

    r = _create_export(client, idem="f2-perm")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    c = client.post(
        f"/api/v1/pii/export-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 200, c.text
    # 导出文件应位于受限私有目录（crossborder_pii_dsr），POSIX 下权限 0600
    base = os.path.join(tempfile.gettempdir(), "crossborder_pii_dsr")
    files = []
    if os.path.isdir(base):
        files = [f for f in os.listdir(base) if f.startswith("dsr_export_")]
    assert files, "导出成功应生成受限目录内的导出文件"
    fpath = os.path.join(base, files[0])
    if os.name == "posix":
        mode = stat_mod.S_IMODE(os.stat(fpath).st_mode)
        assert mode == 0o600, f"导出文件权限应为 0600，实际 {oct(mode)}"


# --------------------------------------------------------------------------- #
# 12) F2：过期惰性清理（下载过期后文件被删且令牌失效）
# --------------------------------------------------------------------------- #
def test_expired_download_lazy_cleanup(client, engine) -> None:
    import os
    from datetime import datetime, timedelta

    r = _create_export(client, idem="f2-expire")
    body = r.json()
    dsr_id = body["id"]
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    c = client.post(
        f"/api/v1/pii/export-requests/{dsr_id}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 200
    token = c.json()["download_token"]

    from app.services.pii_dsr_service import PiiDsrService
    with Session(engine) as s:
        req = s.get(PiiDsrRequest, dsr_id)
        svc = PiiDsrService(s, _ctx(ORG_A, USER_A_OWNER))
        path = svc._export_file_path(req)
        assert os.path.exists(path)
        # 人为过期
        req.download_expires_at = datetime.utcnow() - timedelta(seconds=1)
        s.commit()

    # GET 触发惰性清理：文件被删、令牌失效
    g = client.get(f"/api/v1/pii/export-requests/{dsr_id}", headers=hdr())
    assert g.status_code == 200
    with Session(engine) as s:
        req = s.get(PiiDsrRequest, dsr_id)
        svc = PiiDsrService(s, _ctx(ORG_A, USER_A_OWNER))
        assert not os.path.exists(svc._export_file_path(req)), "过期后应删除临时文件"
    # 用旧令牌下载应被拒
    d = client.get(
        f"/api/v1/pii/export-requests/{dsr_id}/download?token={token}", headers=hdr()
    )
    assert d.status_code == 403


# --------------------------------------------------------------------------- #
# 13) F6：(org,user) 限流 429
# --------------------------------------------------------------------------- #
def test_rate_limit_429(client, monkeypatch) -> None:
    from app.services import rate_limit as rl
    from app.core.config import get_settings as _gs

    # 打开一个很小窗口的限流
    monkeypatch.setenv("PII_DSR_RATE_LIMIT_PER_WINDOW", "2")
    monkeypatch.setenv("PII_DSR_RATE_LIMIT_WINDOW_SECONDS", "60")
    _gs.cache_clear()
    rl.reset_rate_limit_store_for_tests(rl.InMemoryRateLimitStore())

    codes = []
    for i in range(4):
        r = _create_export(client, idem=f"rl-{i}")
        codes.append(r.status_code)
    # 前两个放行(201)，之后超限 429
    assert codes[0] == 201 and codes[1] == 201, codes
    assert 429 in codes, codes
    # 429 响应 code 字段
    r = _create_export(client, idem="rl-last")
    assert r.status_code == 429 and r.json()["code"] == "rate_limited"

    rl.reset_rate_limit_store_for_tests(None)
    monkeypatch.delenv("PII_DSR_RATE_LIMIT_PER_WINDOW", raising=False)
    monkeypatch.delenv("PII_DSR_RATE_LIMIT_WINDOW_SECONDS", raising=False)
    _gs.cache_clear()


# --------------------------------------------------------------------------- #
# 14) TASK-02 N1：删除审计顺序（started / executed / failed 区分）；
#     不允许在删除成功前记 executed；审计失败不得返成功；重复/终态不可变。
# --------------------------------------------------------------------------- #
def _create_delete(client, order=ORDER_ID, store=STORE_A, idem="del-default"):
    return client.post(
        "/api/v1/pii/deletion-requests",
        json={"store_id": store, "external_order_id": order, "reason": "PDPA erasure"},
        headers={**hdr(), "Idempotency-Key": idem},
    )


def test_delete_executed_recorded_after_success(client, engine) -> None:
    r = _create_delete(client, idem="n1-ok")
    assert r.status_code == 201, r.text
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    c = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 200 and c.json()["status"] == "completed"
    with Session(engine) as s:
        acts = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert "pii.delete_started" in acts
        assert "pii.delete_executed" in acts
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status == PIIStatus.PURGED


def test_delete_failure_records_started_and_failed_not_executed(client, engine, monkeypatch) -> None:
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="n1-fail")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))

    def _boom(self, *a, **k):
        raise RuntimeError("delete backend down")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _boom)
    c = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 400, c.text  # DsrError -> 400
    with Session(engine) as s:
        acts = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert "pii.delete_started" in acts
        assert "pii.delete_failed" in acts
        assert "pii.delete_executed" not in acts  # 删除未成功，绝不记 executed
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status != PIIStatus.PURGED
        assert s.get(PiiDsrRequest, body["id"]).status.value == "failed"


def test_delete_success_audit_failure_failclosed_rolls_back(client, engine, monkeypatch) -> None:
    r = _create_delete(client, idem="n1-auditfail")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))

    orig_record = AuditService.record

    def _selective(self, action, *a, **k):
        if action == "pii.delete_executed":
            raise RuntimeError("audit down on delete success")
        return orig_record(self, action, *a, **k)

    monkeypatch.setattr(AuditService, "record", _selective)
    c = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 503 and c.json()["code"] == "audit_failed"
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status != PIIStatus.PURGED  # 审计失败 -> 回滚，未删除
        assert row.buyer_name == SECRET_NAME
        assert s.get(PiiDsrRequest, body["id"]).status.value != "completed"


def test_delete_repeat_confirm_idempotent_and_terminal_immutable(client, engine) -> None:
    r = _create_delete(client, idem="n1-repeat")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    c1 = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c1.status_code == 200 and c1.json()["status"] == "completed"
    # 重复确认 -> 200 幂等（completed），不再执行
    c2 = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c2.status_code == 200 and c2.json()["status"] == "completed"
    # 终态不可变：人为置 failed 后 confirm -> 409
    with Session(engine) as s:
        req = s.get(PiiDsrRequest, body["id"])
        req.status = req.status.__class__.FAILED
        s.commit()
    c3 = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c3.status_code == 409, c3.text


# --------------------------------------------------------------------------- #
# 15) P2.6-005 OBS-1：删除流程事务一致性（8 类）
#     - 删除前异常 / flush 后异常 / 删除后审计失败 / 删除失败状态一致性
#     - 重复幂等 / 跨租户拒绝 / 未审批拒绝 / N1 回归（成功 + 失败）
#   核心不变量：绝不在 delete_subject_pii 已 flush 部分变更后先 commit 再抛错；
#   异常先 rollback（丢弃部分删除），再在独立事务置 FAILED + 记 delete_failed（fail-closed）。
# --------------------------------------------------------------------------- #
def _audit_actions(session: Session) -> list[str]:
    return [a.action for a in session.execute(select(AuditLog)).scalars()]


def test_obs1_delete_pre_delete_exception_no_partial(client, engine, monkeypatch) -> None:
    """① 删除前异常：删除后端在任何 PII 改动前抛错 -> PII 完整保留、DSR=failed、started+failed 有、executed 无。"""
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="obs1-pre")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))

    def _boom(self, *a, **k):
        raise RuntimeError("delete backend down before mutation")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _boom)
    c = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 400, c.text
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status != PIIStatus.PURGED
        assert row.buyer_name == SECRET_NAME and row.buyer_phone == SECRET_PHONE
        assert s.get(PiiDsrRequest, body["id"]).status.value == "failed"
        acts = _audit_actions(s)
        assert "pii.delete_started" in acts
        assert "pii.delete_failed" in acts
        assert "pii.delete_executed" not in acts


def test_obs1_delete_flush_then_exception_rolls_back_partial(client, engine, monkeypatch) -> None:
    """② flush 后异常（OBS-1 核心）：delete_subject_pii 已 flush 部分 PII 删除后再抛错
    -> 必须先回滚（PII 完整恢复），绝不 commit 部分删除；DSR=failed、started+failed 有、executed 无。
    该用例在修复前会失败：旧通用 except 会先 commit 部分删除再抛错（部分删除 + DSR=FAILED 不一致）。"""
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="obs1-flush")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))

    def _partial_then_boom(self, store_id, external_order_id):
        obj = self.repo.get_by_order(store_id, external_order_id)
        # 复现 delete_subject_pii 的「部分删除 + flush」——OBS-1 的关键前置
        obj.buyer_name = None
        obj.buyer_phone = None
        obj.buyer_address = None
        obj.status = PIIStatus.PURGED
        self.session.flush()
        raise RuntimeError("delete backend down after partial flush")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _partial_then_boom)
    c = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 400, c.text
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        # 关键断言：部分删除必须被回滚，PII 不得处于「部分删除」状态
        assert row.status != PIIStatus.PURGED, "OBS-1：不得 commit 部分删除"
        assert row.buyer_name == SECRET_NAME
        assert row.buyer_phone == SECRET_PHONE
        assert row.buyer_address == SECRET_ADDR
        assert s.get(PiiDsrRequest, body["id"]).status.value == "failed"
        acts = _audit_actions(s)
        assert "pii.delete_started" in acts
        assert "pii.delete_failed" in acts
        assert "pii.delete_executed" not in acts


def test_obs1_delete_executed_audit_failure_failclosed_rolls_back(client, engine, monkeypatch) -> None:
    """③ 删除后审计失败：删除成功但 delete_executed 审计失败 -> 503 audit_failed、回滚删除、不 completed、无 executed。"""
    r = _create_delete(client, idem="obs1-execaudit")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))

    orig = AuditService.record

    def _sel(self, action, *a, **k):
        if action == "pii.delete_executed":
            raise RuntimeError("audit down on delete executed")
        return orig(self, action, *a, **k)

    monkeypatch.setattr(AuditService, "record", _sel)
    c = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 503 and c.json()["code"] == "audit_failed"
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status != PIIStatus.PURGED and row.buyer_name == SECRET_NAME
        assert s.get(PiiDsrRequest, body["id"]).status.value != "completed"
        assert "pii.delete_executed" not in _audit_actions(s)


def test_obs1_delete_failure_state_consistency(client, engine, monkeypatch) -> None:
    """④ 删除失败状态一致性：DSR=failed、result 记录 error 类型且不含 PII 明文、completed_at 为空。"""
    import json as _json
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="obs1-consistency")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))

    def _boom(self, *a, **k):
        raise RuntimeError("delete down")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _boom)
    c = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 400, c.text
    with Session(engine) as s:
        req = s.get(PiiDsrRequest, body["id"])
        assert req.status.value == "failed"
        assert req.completed_at is None
        assert req.result and req.result.get("error") == "RuntimeError"
        blob = _json.dumps(req.result, ensure_ascii=False)
        assert SECRET_NAME not in blob and SECRET_PHONE not in blob and SECRET_ADDR not in blob


def test_obs1_delete_repeat_confirm_idempotent(client, engine) -> None:
    """⑤ 重复幂等：删除 completed 后重复 confirm -> 200 completed，不再执行（仅一次 delete_executed）。"""
    r = _create_delete(client, idem="obs1-repeat")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    c1 = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c1.status_code == 200 and c1.json()["status"] == "completed"
    c2 = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c2.status_code == 200 and c2.json()["status"] == "completed"
    with Session(engine) as s:
        assert _audit_actions(s).count("pii.delete_executed") == 1


def test_obs1_delete_cross_tenant_rejected(client) -> None:
    """⑥ 跨租户拒绝：org B 身份读取 org A 的删除 DSR 或对 org A store 发起删除 -> 403。"""
    r = _create_delete(client, idem="obs1-cross-src")
    dsr_id = r.json()["id"]
    g = client.get(
        f"/api/v1/pii/deletion-requests/{dsr_id}",
        headers=hdr(ORG_B, USER_A_OWNER, "owner"),
    )
    assert g.status_code == 403, g.text
    r2 = client.post(
        "/api/v1/pii/deletion-requests",
        json={"store_id": STORE_A, "external_order_id": ORDER_ID, "reason": "x"},
        headers={**hdr(ORG_B, USER_A_OWNER, "owner"), "Idempotency-Key": "obs1-cross"},
    )
    assert r2.status_code == 403, r2.text


def test_obs1_delete_without_approval_rejected(client, engine) -> None:
    """⑦ 未审批拒绝：未审批直接 confirm 删除 -> 403 approval_required，PII 不删除、DSR 不 completed。"""
    r = _create_delete(client, idem="obs1-noappr")
    body = r.json()
    c = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 403, c.text
    assert c.json().get("code") == "approval_required"
    with Session(engine) as s:
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status != PIIStatus.PURGED
        assert s.get(PiiDsrRequest, body["id"]).status.value != "completed"


def test_obs1_n1_success_order(client, engine) -> None:
    """⑧a N1 回归（成功）：started 在 executed 之前；executed 仅在删除成功后；PII 已 PURGED。"""
    r = _create_delete(client, idem="obs1-n1-ok")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    c = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 200 and c.json()["status"] == "completed"
    with Session(engine) as s:
        acts = _audit_actions(s)
        assert "pii.delete_started" in acts and "pii.delete_executed" in acts
        assert acts.index("pii.delete_started") < acts.index("pii.delete_executed")
        row = s.execute(select(OrderBuyerPII).where(
            OrderBuyerPII.external_order_id == ORDER_ID)).scalar_one()
        assert row.status == PIIStatus.PURGED


def test_obs1_n1_failure_order(client, engine, monkeypatch) -> None:
    """⑧b N1 回归（失败）：started -> failed，且绝无 executed；删除失败不产生「已完成」审计。"""
    from app.services.pii_service import PiiService

    r = _create_delete(client, idem="obs1-n1-fail")
    body = r.json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))

    def _boom(self, *a, **k):
        raise RuntimeError("delete down")

    monkeypatch.setattr(PiiService, "delete_subject_pii", _boom)
    c = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 400, c.text
    with Session(engine) as s:
        acts = _audit_actions(s)
        assert "pii.delete_started" in acts and "pii.delete_failed" in acts
        assert "pii.delete_executed" not in acts
        assert acts.index("pii.delete_started") < acts.index("pii.delete_failed")


# --------------------------------------------------------------------------- #
# 16) L4（P2.7-003）：DSR 删除确认并发安全——原子条件更新（行锁）门控
#     真实 MySQL8 InnoDB 并发 = NOT VERIFIED（本机无实例）；此处为逻辑级并发单测：
#     原子条件 UPDATE `... WHERE status='approved'` 保证并发确认仅一个能认领执行。
# --------------------------------------------------------------------------- #
def test_l4_dsr_atomic_claim_gate_only_one_wins(client, engine) -> None:
    from app.security.tenant import TenantContext
    from app.services.pii_dsr_service import PiiDsrService

    body = client.post(
        "/api/v1/pii/deletion-requests",
        json={"store_id": STORE_A, "external_order_id": ORDER_ID, "reason": "concurrency gate"},
        headers={**hdr(), "Idempotency-Key": "l4-gate"},
    ).json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))

    ctx = TenantContext(organization_id=ORG_A, user_id=USER_A_OWNER, role="owner")
    with Session(engine) as s:
        svc = PiiDsrService(s, ctx)
        req = svc.get(body["id"])  # 触发 pending -> approved（reconcile）
        assert req is not None
        # 第一次认领（等价的第一个并发 confirm）成功：approved -> executing
        assert svc._claim_for_execution(body["id"]) is True
        # 第二个并发 confirm 认领失败（rowcount==0，不再执行任何 PII 操作）
        assert svc._claim_for_execution(body["id"]) is False
        s.rollback()


def test_l4_dsr_atomic_claim_rejected_on_terminal(client, engine) -> None:
    from app.security.tenant import TenantContext
    from app.services.pii_dsr_service import PiiDsrService

    body = client.post(
        "/api/v1/pii/deletion-requests",
        json={"store_id": STORE_A, "external_order_id": ORDER_ID, "reason": "terminal gate"},
        headers={**hdr(), "Idempotency-Key": "l4-term"},
    ).json()
    _approve(client, body["approval_id"], hdr(ORG_A, USER_A_ADMIN, "admin"))
    c = client.post(
        f"/api/v1/pii/deletion-requests/{body['id']}/confirm",
        json={"confirm_token": body["confirm_token"]}, headers=hdr(),
    )
    assert c.status_code == 200 and c.json()["status"] == "completed"

    ctx = TenantContext(organization_id=ORG_A, user_id=USER_A_OWNER, role="owner")
    with Session(engine) as s:
        svc = PiiDsrService(s, ctx)
        # 终态不可再认领执行（防止重复/串发执行）
        assert svc._claim_for_execution(body["id"]) is False
        s.rollback()



