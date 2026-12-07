"""P2.8-07 端到端验收（场景 A–F）— QA 真实验收（Python 3.12）。

真实验收口径（不伪造）：
- **真实 FastAPI app / 真实路由 / 真实 Service 层 / 真实 SEC-1 多租户 / 真实审计**
  （``app.main:app`` + ``TestClient``，进程内 ASGI 真实调用链）。
- 数据库：**内存 SQLite**（``Base.metadata.create_all``）；平台客户端：**MockShopeeClient**。
- 因此本套件**不覆盖真实 MySQL8 / Redis / Celery Worker / 真实 Shopee 联调** —— 这些
  在断言中如实标注 ``NOT VERIFIED``（真实中间件由 TASK-05 infra 验证；真实 Shopee 无凭证）。

场景映射：
  A 新用户：注册(open)/登录/建组织/绑设备(配对)/刷新轮换保持/登出旧 Token 失效
  B 加店铺：OAuth 新增授权 / Local·CB / 凭证(写不可回读)/测试连接(mock 明示)/重授权/解绑/无凭证拒绝
  C 同步：商品/订单/库存 触发+状态+列表+幂等(重复不重复记录)+去重+部分成功+超时+失败重试
  D Agent 只读分析：查店铺/商品/最近订单(PII 脱敏)/库存不足/最近同步状态/近一天订单统计
  E 多租户安全：A/B 互不可见 + 移除 Membership 禁访 + 设备撤销旧凭证失效 + 越权切换拒绝
  F 异常恢复：Token 失效 / 限流 429 / Redis 不可用 fail-closed 503 / 超时 / Worker 复验失败+恢复 /
             DB 异常注入 500+恢复 / 重复同步去重 / 部分失败

运行：
    .venv312\\Scripts\\python.exe -m pytest qa/test_p2_8_e2e_acceptance.py -v
"""
from __future__ import annotations

import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import BigInteger, create_engine, event, inspect
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

# SQLite 仅在 INTEGER PRIMARY KEY 上自增，BigInteger 主键（部分模型）不自动赋值。
# 为在内存 SQLite 上真实驱动这些表（OAuthState/Store/PlatformAccount/PlatformCredential 等），
# 在 flush 前为 BigInteger 主键的空值分配唯一 id（仅测试用；MySQL8 由数据库自增）。
# 通过 fixture 注册/注销，避免影响其他 QA 用例。
_BIGINT_SEQ = {"v": 100000}


def _assign_bigint_pks(session, flush_context, instances):  # noqa: ANN001
    for obj in list(session.new):
        mapper = inspect(obj).mapper
        pk = mapper.primary_key[0]
        if isinstance(pk.type, BigInteger) and getattr(obj, pk.key, None) is None:
            _BIGINT_SEQ["v"] += 1
            setattr(obj, pk.key, _BIGINT_SEQ["v"])

import app.models  # noqa: F401  注册所有模型（含 P2.8 新表）
from app.adapters.platforms.shopee.mock import MockShopeeClient, transient
from app.api.biz_deps import get_capability_registry, get_shopee_client
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.store import Store
from app.security.membership import membership_cache
from app.services.identity_service import reset_pairing_attempts_for_tests
from app.services.rate_limit import InMemoryRateLimitStore, reset_rate_limit_store_for_tests

from _p2_8_seed import (  # noqa: E402
    ACCESS_TOKEN_A,
    LOW_STOCK_THRESHOLD,
    ORG_A,
    ORG_B,
    PASSWORD,
    PATH_ITEM_LIST,
    PASSWORD as _PW,  # noqa: F401
    STORE_A,
    STORE_B,
    STORE_NOACC,
    USER_A,
    build_mock,
    seed_core,
)

REDIRECT_URI = "http://127.0.0.1:9999/callback"


# --------------------------------------------------------------------------- #
# 夹具：真实 app + 内存 SQLite + Mock 客户端 + 全量安全环境变量
# --------------------------------------------------------------------------- #
@pytest.fixture()
def ctx(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", "p28-qa-e2e-jwt-secret-do-not-use")
    monkeypatch.setenv("AUTH_JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p28-qa-e2e-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p28-qa-e2e-license-pepper")
    monkeypatch.setenv("PAIRING_CODE_PEPPER", "p28-qa-e2e-pairing-pepper")
    monkeypatch.setenv("DEVICE_CREDENTIAL_PEPPER", "p28-qa-e2e-device-pepper")
    monkeypatch.setenv("REGISTRATION_MODE", "open")
    monkeypatch.setenv("AUTH_RATE_LIMIT_BACKEND", "memory")
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_WINDOW", "100000")
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "600001")
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_P28_QA_NOT_REAL")
    monkeypatch.setenv("PLATFORM_OAUTH_ALLOWED_REDIRECT_URIS", REDIRECT_URI)
    monkeypatch.setenv("PLATFORM_OAUTH_REQUIRE_HTTPS", "true")
    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    event.listen(Session, "before_flush", _assign_bigint_pks)
    Base.metadata.create_all(engine)
    seed_core(engine)
    mock = build_mock()

    membership_cache.clear()
    reset_pairing_attempts_for_tests()
    reset_rate_limit_store_for_tests(InMemoryRateLimitStore())

    def _override_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_shopee_client] = lambda: mock
    app.dependency_overrides[get_capability_registry] = lambda: __import__(
        "app.adapters.platforms.shopee.registry", fromlist=["CapabilityRegistry"]
    ).CapabilityRegistry()

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, engine, mock

    app.dependency_overrides.clear()
    membership_cache.clear()
    reset_pairing_attempts_for_tests()
    try:
        event.remove(Session, "before_flush", _assign_bigint_pks)
    except Exception:  # noqa: BLE001
        pass
    engine.dispose()
    get_settings.cache_clear()


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def login(client: TestClient, email: str, password: str = PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def access(client: TestClient, email: str, password: str = PASSWORD) -> str:
    r = login(client, email, password)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def ids(body: dict) -> list:
    return [it.get("id") for it in (body.get("items") or [])]


def _new_code() -> str:
    return "QACODE-" + uuid.uuid4().hex[:12]


# =========================================================================== #
# 场景 A — 新用户（注册/登录/建组织/绑设备/刷新保持/登出旧 Token 失效）
# =========================================================================== #
def test_scenario_a_new_user_lifecycle(ctx):
    client, engine, _mock = ctx

    # A1 开放注册（真实注册流程，创建个人组织，注册者 owner）
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "newbie-a@example.com", "password": "NewbiePwd1!", "display_name": "Newbie A"},
    )
    assert r.status_code == 201, r.text
    reg = r.json()
    assert reg["user"]["email"] == "newbie-a@example.com"
    assert reg["active_org"]["role"] == "owner"
    assert reg["access_token"]

    # A2 登录 + 当前用户
    r = login(client, "newbie-a@example.com", "NewbiePwd1!")
    assert r.status_code == 200, r.text
    body = r.json()
    token = body["access_token"]
    assert body["token_type"] == "Bearer"
    me = client.get("/api/v1/auth/me", headers=bearer(token))
    assert me.status_code == 200 and me.json()["user"]["email"] == "newbie-a@example.com"

    # A3 刷新轮换 + 保持（旧 refresh 重放 → 整族撤销 401）
    old_refresh = body["refresh_token"]
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert r.status_code == 200, r.text
    rotated = r.json()
    assert rotated["refresh_token"] != old_refresh
    assert client.get("/api/v1/auth/me", headers=bearer(rotated["access_token"])).status_code == 200
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert r.status_code == 401 and r.json()["code"] == "token_revoked", r.text

    # A4 登出 → 该 refresh 失效（旧 Token 失效）
    r = login(client, "newbie-a@example.com", "NewbiePwd1!")
    lb = r.json()
    assert client.post("/api/v1/auth/logout", json={"refresh_token": lb["refresh_token"]}).status_code == 200
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": lb["refresh_token"]})
    assert r.status_code == 401, r.text

    # A5 建组织（真实 CRUD）
    token = access(client, "newbie-a@example.com", "NewbiePwd1!")
    r = client.post("/api/v1/orgs", json={"name": "Newbie Second Co"}, headers=bearer(token))
    assert r.status_code == 201, r.text
    new_ref = r.json()["org_ref"]
    r = client.get("/api/v1/orgs", headers=bearer(token))
    refs = {o["org_ref"] for o in r.json()["items"]}
    assert new_ref in refs and len(refs) >= 2

    # A6 绑设备：配对码 → 兑换设备凭证 → 设备凭证换短期用户 JWT → 可访问当前用户
    r = client.post("/api/v1/identity/devices/pairing-codes", json={}, headers=bearer(token))
    assert r.status_code == 201, r.text
    code = r.json()["pairing_code"]
    r = client.post(
        "/api/v1/identity/devices/pair",
        json={"pairing_code": code, "device_name": "QA E2E Device", "platform": "dsh"},
    )
    assert r.status_code == 201, r.text
    secret = r.json()["device_credential"]
    assert secret
    r = client.post("/api/v1/identity/mcp/token", headers={"Authorization": f"Device {secret}"})
    assert r.status_code == 200, r.text
    mcp_token = r.json()["access_token"]
    assert client.get("/api/v1/auth/me", headers=bearer(mcp_token)).status_code == 200


# =========================================================================== #
# 场景 B — 加店铺（新增/Local|CB/凭证/测试连接/授权/更新/解绑）
# =========================================================================== #
def test_scenario_b_add_store_lifecycle(ctx):
    client, engine, _mock = ctx
    token = access(client, "owner-a@example.com")
    h = bearer(token)

    # B1 Local / CB：种子店 A=跨境、B=本地（通过授权状态端点确认 shop_type）
    r = client.get(f"/api/v1/stores/{STORE_A}/authorization", headers=h)
    assert r.status_code == 200 and r.json()["shop_type"] == "cross_border", r.text
    tb = access(client, "owner-b@example.com")
    r = client.get(f"/api/v1/stores/{STORE_B}/authorization", headers=bearer(tb))
    assert r.status_code == 200 and r.json()["shop_type"] == "local", r.text

    # B2 新增店铺：OAuth authorize（仅返回 state/url，无 Token）→ callback（Mock 授权）
    r = client.get("/api/v1/oauth/authorize", params={"redirect_uri": REDIRECT_URI}, headers=h)
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st and "access_token" not in r.text
    r = client.get(
        "/api/v1/oauth/callback",
        params={"code": _new_code(), "state": st, "shop_id": "770001", "redirect_uri": REDIRECT_URI},
        headers=h,
    )
    assert r.status_code == 200, r.text
    cb = r.json()
    assert cb["status"] == "authorized" and cb["mock"] is True
    new_store = cb["store_id"]
    assert new_store in ids(client.get("/api/v1/stores", headers=h).json())

    # B3 凭证：写入（更新）→ 只写不可回读（响应无明文）+ 掩码
    r = client.post(
        f"/api/v1/stores/{new_store}/credentials",
        json={"access_token": "NEW-SECRET-XYZ-123", "refresh_token": "NEW-REFRESH-ABC-456",
              "access_expires_in": 3600, "scopes": "product,order"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert "NEW-SECRET-XYZ-123" not in r.text and "NEW-REFRESH-ABC-456" not in r.text
    assert r.json()["has_access_token"] is True
    for c in r.json()["credentials"]:
        assert c["masked_value"].startswith("***")

    # B4 授权状态（掩码）+ 失效提醒（临期）
    g = client.get(f"/api/v1/stores/{new_store}/credentials", headers=h)
    assert g.status_code == 200 and "NEW-SECRET-XYZ-123" not in g.text and g.json()["present"] is True
    e = client.get(f"/api/v1/stores/{new_store}/credentials/expiry", headers=h, params={"within_seconds": 86400})
    assert e.status_code == 200 and e.json()["has_expiring"] is True

    # B5 测试连接：Mock 模式明确标记（ok/mode=mock/mock=true，且无 Secret）
    t = client.post(f"/api/v1/stores/{new_store}/credentials/test", headers=h)
    assert t.status_code == 200, t.text
    tb2 = t.json()
    assert tb2["ok"] is True and tb2["mode"] == "mock" and tb2["mock"] is True
    assert "NEW-SECRET-XYZ-123" not in t.text

    # B6 重授权 → AUTHORIZING；解绑 → UNAUTHORIZED + 凭证撤销
    r = client.post(f"/api/v1/stores/{new_store}/reauth", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "authorizing", r.text
    r = client.post(f"/api/v1/stores/{new_store}/unbind", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "unauthorized" and r.json()["credentials_revoked"] >= 1

    # B7 无凭证店铺：测试连接 409（无平台账号，明确拒绝而非伪造成功）
    r = client.post(f"/api/v1/stores/{STORE_NOACC}/credentials/test", headers=h)
    assert r.status_code == 409, r.text


# =========================================================================== #
# 场景 C — 同步（商品/订单/库存；状态/列表/幂等/去重/部分成功/超时/重试）
# =========================================================================== #
def test_scenario_c_sync_happy_path(ctx):
    client, _engine, _mock = ctx
    h = bearer(access(client, "owner-a@example.com"))

    for res in ("products", "orders", "inventory"):
        r = client.post(
            "/api/v1/sync/jobs",
            json={"store_id": STORE_A, "resources": [res], "run_immediately": True},
            headers=h,
        )
        assert r.status_code == 201, r.text
        item = r.json()["items"][0]
        assert item["status"] == "success", (res, item)
        assert item["platform"] == "shopee"
        assert item["started_at"] and item["finished_at"]

    # 任务列表（最近同步状态）
    r = client.get("/api/v1/sync/jobs", headers=h)
    assert r.status_code == 200 and len(r.json()["items"]) >= 3

    # 本地镜像读取
    prods = client.get(f"/api/v1/sync/stores/{STORE_A}/synced/products", headers=h).json()["items"]
    assert {p["item_id"] for p in prods} == {1, 2, 3}
    orders = client.get(f"/api/v1/sync/stores/{STORE_A}/synced/orders", headers=h).json()["items"]
    assert {o["order_sn"] for o in orders} == {"SN1", "SN2"}
    inv = client.get(f"/api/v1/sync/stores/{STORE_A}/synced/inventory", headers=h).json()["items"]
    avail = {i["item_id"]: i["available"] for i in inv}
    assert avail.get(1) == 5 and avail.get(2) == 3 and avail.get(3) == 0
    # PII 脱敏（订单买家仅脱敏占位）
    for o in orders:
        assert "Alice" not in str(o.get("recipient")) and "Bob" not in str(o.get("recipient"))


def test_scenario_c_idempotent_no_duplicates(ctx):
    client, _engine, _mock = ctx
    h = bearer(access(client, "owner-a@example.com"))
    for _ in range(2):
        r = client.post(
            "/api/v1/sync/jobs",
            json={"store_id": STORE_A, "resources": ["products"], "run_immediately": True},
            headers=h,
        )
        assert r.status_code == 201, r.text
    prods = client.get(f"/api/v1/sync/stores/{STORE_A}/synced/products", headers=h).json()["items"]
    assert len(prods) == 3  # 重复执行不重复记录
    # 第二次为更新而非新增
    assert r.json()["items"][0]["stats"]["created"] == 0


def test_scenario_c_dedup_inflight(ctx):
    client, _engine, _mock = ctx
    h = bearer(access(client, "owner-a@example.com"))
    r1 = client.post("/api/v1/sync/jobs", json={"store_id": STORE_A, "resources": ["products"]}, headers=h)
    assert r1.status_code == 201, r1.text
    j1 = r1.json()["items"][0]
    assert j1["status"] == "pending" and j1["deduplicated"] is False
    r2 = client.post("/api/v1/sync/jobs", json={"store_id": STORE_A, "resources": ["products"]}, headers=h)
    j2 = r2.json()["items"][0]
    assert j2["id"] == j1["id"] and j2["deduplicated"] is True


def test_scenario_c_partial_and_timeout(ctx):
    client, _engine, _mock = ctx
    h = bearer(access(client, "owner-a@example.com"))
    # 部分成功（max_items 截断）
    r = client.post(
        "/api/v1/sync/jobs",
        json={"store_id": STORE_A, "resources": ["products"], "run_immediately": True,
              "scope": {"max_items": 1}},
        headers=h,
    )
    item = r.json()["items"][0]
    assert item["status"] == "partial_success" and item["stats"]["truncated"] is True
    assert item["stats"]["fetched"] == 1
    # 超时（timeout_seconds<=0 → PARTIAL_SUCCESS + error=timeout）
    r = client.post(
        "/api/v1/sync/jobs",
        json={"store_id": STORE_A, "resources": ["inventory"], "run_immediately": True,
              "scope": {"timeout_seconds": 0}},
        headers=h,
    )
    item = r.json()["items"][0]
    assert item["status"] == "partial_success" and "timeout" in (item.get("error") or "").lower()


def test_scenario_c_retry_then_success(ctx):
    client, _engine, mock = ctx
    h = bearer(access(client, "owner-a@example.com"))
    # 注入两次瞬时错误（限流/抖动）→ 引擎有限重试后成功
    mock.fail_script[PATH_ITEM_LIST] = [transient(), transient()]
    r = client.post(
        "/api/v1/sync/jobs",
        json={"store_id": STORE_A, "resources": ["products"], "run_immediately": True},
        headers=h,
    )
    item = r.json()["items"][0]
    assert item["status"] == "success", item
    prods = client.get(f"/api/v1/sync/stores/{STORE_A}/synced/products", headers=h).json()["items"]
    assert {p["item_id"] for p in prods} == {1, 2, 3}


# =========================================================================== #
# 场景 D — Agent 只读分析（查店铺/商品/最近订单/库存不足/最近同步/近一天订单统计）
# =========================================================================== #
def test_scenario_d_agent_readonly_analytics(ctx):
    client, _engine, _mock = ctx
    h = bearer(access(client, "owner-a@example.com"))

    # 查店铺（仅本组织；Agent 工具 list_stores 的等价只读投影）
    stores = client.get("/api/v1/stores", headers=h).json()["items"]
    assert STORE_A in [s["id"] for s in stores]

    # 查商品
    prods = client.get(f"/api/v1/stores/{STORE_A}/products", headers=h, params={"page_size": 100}).json()["items"]
    assert {p["item_id"] for p in prods} == {1, 2, 3}

    # 最近订单 + 订单详情 PII 脱敏
    orders = client.get(f"/api/v1/stores/{STORE_A}/orders", headers=h).json()["items"]
    sns = [o["order_sn"] for o in orders]
    assert sns == ["SN1", "SN2"]
    detail = client.get(f"/api/v1/stores/{STORE_A}/orders/SN1", headers=h)
    assert detail.status_code == 200, detail.text
    raw = detail.text
    assert "Alice Real Name" not in raw and "0900000000" not in raw
    assert (detail.json().get("recipient_address") or {}).get("masked") is True

    # 库存不足（available < LOW_STOCK_THRESHOLD）
    inv = client.get(f"/api/v1/stores/{STORE_A}/inventory", headers=h, params={"page_size": 100}).json()["items"]
    low = sorted(i["item_id"] for i in inv if (i.get("available") or 0) < LOW_STOCK_THRESHOLD)
    assert low == [2, 3], [(i["item_id"], i.get("available")) for i in inv]

    # 近一天订单统计（Agent 组合 list_orders + get_order 的 create_time 过滤）
    now_ts = datetime.utcnow().timestamp()
    last_day = []
    for sn in sns:
        d = client.get(f"/api/v1/stores/{STORE_A}/orders/{sn}", headers=h).json()
        ct = d.get("create_time")
        if ct is not None and (now_ts - int(ct)) <= 24 * 3600:
            last_day.append(d)
    by_status: dict[str, int] = {}
    for d in last_day:
        k = d.get("order_status") or "UNKNOWN"
        by_status[k] = by_status.get(k, 0) + 1
    assert len(last_day) == 1 and by_status.get("READY_TO_SHIP") == 1, by_status

    # 最近同步状态（先触发一次商品同步，再查任务）
    client.post("/api/v1/sync/jobs",
                json={"store_id": STORE_A, "resources": ["products"], "run_immediately": True}, headers=h)
    jobs = client.get("/api/v1/sync/jobs", headers=h).json()["items"]
    assert any(j["resource"] == "products" and j["status"] == "success" for j in jobs)


# =========================================================================== #
# 场景 E — 多租户安全（互不可见 + 移除 Membership 禁访 + 设备撤销旧凭证失效）
# =========================================================================== #
def test_scenario_e_multi_tenant_and_device_revoke(ctx):
    client, _engine, _mock = ctx
    ha = bearer(access(client, "owner-a@example.com"))
    hb = bearer(access(client, "owner-b@example.com"))

    # E1 A/B 店铺互不可见
    ids_a = ids(client.get("/api/v1/stores", headers=ha).json())
    ids_b = ids(client.get("/api/v1/stores", headers=hb).json())
    assert STORE_A in ids_a and STORE_B not in ids_a
    assert STORE_B in ids_b and STORE_A not in ids_b

    # E2 跨租户访问 → 403（含凭证端点）
    assert client.get(f"/api/v1/stores/{STORE_B}/products", headers=ha).status_code == 403
    assert client.get(f"/api/v1/stores/{STORE_B}/credentials", headers=ha).status_code == 403

    # E3 移除 Membership 后禁访
    admin_token = access(client, "admin-a@example.com")
    assert client.get("/api/v1/stores", headers=bearer(admin_token)).status_code == 200
    r = client.delete("/api/v1/orgs/acme/members/mem_a_admin", headers=ha)
    assert r.status_code == 200, r.text
    assert client.get("/api/v1/stores", headers=bearer(admin_token)).status_code == 403

    # E4 越权切换非成员组织 → 403 not_a_member
    r = client.post("/api/v1/identity/orgs/beta/switch", headers=ha)
    assert r.status_code == 403 and r.json()["code"] == "not_a_member", r.text

    # E5 设备撤销 → 旧设备凭证换发的在途 JWT 立即失效
    r = client.post("/api/v1/identity/devices/pairing-codes", json={}, headers=ha)
    code = r.json()["pairing_code"]
    r = client.post("/api/v1/identity/devices/pair",
                    json={"pairing_code": code, "device_name": "Revoke Me", "platform": "dsh"})
    secret = r.json()["device_credential"]
    device_ref = r.json()["device_ref"]
    r = client.post("/api/v1/identity/mcp/token", headers={"Authorization": f"Device {secret}"})
    inflight = r.json()["access_token"]
    assert client.get("/api/v1/auth/me", headers=bearer(inflight)).status_code == 200
    r = client.delete(f"/api/v1/identity/devices/{device_ref}", headers=ha)
    assert r.status_code == 200, r.text
    r = client.get("/api/v1/auth/me", headers=bearer(inflight))
    assert r.status_code == 401 and r.json()["code"] == "device_revoked", r.text


# =========================================================================== #
# 场景 F — 异常恢复
# =========================================================================== #
def test_f_invalid_token_401(ctx):
    client, _engine, _mock = ctx
    assert client.get("/api/v1/stores", headers=bearer("not-a-valid-jwt")).status_code == 401
    body = login(client, "owner-a@example.com").json()
    # refresh token 不能当访问令牌
    assert client.get("/api/v1/stores", headers=bearer(body["refresh_token"])).status_code == 401


def test_f_rate_limit_429(ctx, monkeypatch):
    client, _engine, _mock = ctx
    monkeypatch.setenv("AUTH_RATE_LIMIT_BACKEND", "memory")
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_WINDOW", "3")
    get_settings.cache_clear()
    reset_rate_limit_store_for_tests(InMemoryRateLimitStore())
    last = None
    for _ in range(6):
        last = login(client, "owner-b@example.com", "wrong-password")
        if last.status_code == 429:
            break
    assert last is not None and last.status_code == 429 and last.json()["code"] == "rate_limited", last.text


def test_f_redis_unavailable_fail_closed_503(ctx, monkeypatch):
    client, _engine, _mock = ctx

    class _BrokenRedis:
        def incr(self, *a, **k):  # noqa: ANN001
            raise ConnectionError("redis down (injected)")

        def expire(self, *a, **k):  # noqa: ANN001
            raise ConnectionError("redis down (injected)")

    import app.redis_client as redis_mod

    monkeypatch.setenv("AUTH_RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setattr(redis_mod, "get_redis", lambda: _BrokenRedis())
    get_settings.cache_clear()
    r = login(client, "owner-a@example.com")
    assert r.status_code == 503, r.text
    assert r.json()["code"] == "rate_limit_unavailable"


def test_f_worker_reverify_failure_then_recovery(ctx):
    client, engine, _mock = ctx
    h = bearer(access(client, "owner-a@example.com"))
    # 创建待执行任务
    r = client.post("/api/v1/sync/jobs", json={"store_id": STORE_A, "resources": ["products"]}, headers=h)
    job_id = r.json()["items"][0]["id"]
    # 模拟数据异常/越权：篡改店铺归属 → Worker 复验失败（不信任消息内 org）
    with Session(engine) as s:
        st = s.get(Store, STORE_A)
        st.organization_id = ORG_B
        s.commit()
    r = client.post(f"/api/v1/sync/jobs/{job_id}/run", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed" and "store_not_owned" in (r.json().get("error") or "")
    # 恢复归属 → 新任务可成功（恢复能力）
    with Session(engine) as s:
        st = s.get(Store, STORE_A)
        st.organization_id = ORG_A
        s.commit()
    r = client.post("/api/v1/sync/jobs",
                    json={"store_id": STORE_A, "resources": ["products"], "run_immediately": True}, headers=h)
    assert r.json()["items"][0]["status"] == "success"


def test_f_db_error_injected_500_and_recovery(ctx, monkeypatch):
    """DB 异常注入：受控 5xx 且进程可恢复。真实 MySQL8 断开 = NOT VERIFIED（需真实 DB）。"""
    client, _engine, _mock = ctx
    from sqlalchemy.exc import OperationalError

    import app.services.store_service as store_service_mod

    original = store_service_mod.StoreService.list_stores
    calls = {"n": 0}

    def _flaky(self):  # noqa: ANN001
        calls["n"] += 1
        if calls["n"] == 1:
            raise OperationalError("SELECT 1", {}, Exception("db disconnected (injected)"))
        return original(self)

    monkeypatch.setattr(store_service_mod.StoreService, "list_stores", _flaky)
    h = bearer(access(client, "owner-a@example.com"))
    r = client.get("/api/v1/stores", headers=h)
    assert r.status_code == 500, r.text  # 受控 5xx，服务未崩溃
    r = client.get("/api/v1/stores", headers=h)
    assert r.status_code == 200, r.text  # 恢复
