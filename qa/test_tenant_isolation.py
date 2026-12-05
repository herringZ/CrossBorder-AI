"""多租户隔离测试（QA-OWNED）。

覆盖 Brief 工程约束 #7「所有租户数据必须经过服务端权限校验」与 T008 验收点
「多租户越权应返回 403」。

后端在阶段 0 只提供安全基建（``app.security.tenant``），尚无业务路由。
本测试分两层验证：
  1) 基础设施层（真实执行）：``TenantScopedRepository`` 按 org 过滤、``assert_tenant_access`` 拒绝跨租户。
  2) HTTP 契约层（真实执行）：用最小 FastAPI 参考路由 + 异常处理器，把
     ``TenantAccessError`` 映射为 HTTP 403，证明「越权应 403」的契约可实现并被满足。
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.organization import Organization
from app.models.store import Store
from app.security.tenant import (
    TenantAccessError,
    TenantContext,
    TenantScopedRepository,
    assert_tenant_access,
)


class _StoreRepo(TenantScopedRepository):
    model = Store


@pytest.fixture()
def session_factory():
    """内存 SQLite（StaticPool 保证多会话共享同一库），预置两个租户与各自店铺。"""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session(engine) as s:
        s.add_all(
            [
                Organization(id=1, name="Org-A", slug="org-a"),
                Organization(id=2, name="Org-B", slug="org-b"),
                Store(id=10, organization_id=1, name="A-Store", external_store_id="shop-a"),
                Store(id=20, organization_id=2, name="B-Store", external_store_id="shop-b"),
            ]
        )
        s.commit()
    return SessionLocal


# ------------------------- 1. 基础设施层（单元） -------------------------
def test_assert_tenant_access_blocks_cross_tenant() -> None:
    class _Obj:
        organization_id = 1

    assert_tenant_access(TenantContext(organization_id=1), _Obj())  # 同租户放行
    with pytest.raises(TenantAccessError):
        assert_tenant_access(TenantContext(organization_id=2), _Obj())  # 跨租户拒绝


def test_repository_list_is_org_scoped(session_factory) -> None:
    with session_factory() as s:
        rows = _StoreRepo(s, TenantContext(organization_id=1)).list()
    assert {r.id for r in rows} == {10}
    assert all(r.organization_id == 1 for r in rows)


def test_repository_get_blocks_cross_tenant(session_factory) -> None:
    with session_factory() as s:
        repo = _StoreRepo(s, TenantContext(organization_id=1))
        assert repo.get(10) is not None  # 自己的
        with pytest.raises(TenantAccessError):
            repo.get(20)  # 别人的 → 越权异常


def test_repository_add_forces_current_org(session_factory) -> None:
    with session_factory() as s:
        repo = _StoreRepo(s, TenantContext(organization_id=2))
        # 显式 id：SQLite 对 BIGINT 主键不自动自增（MySQL 才会），属测试环境差异
        new = Store(id=30, name="New", external_store_id="shop-new")
        repo.add(new)
        s.commit()
        assert new.organization_id == 2


# ------------------------- 2. HTTP 契约层（403） -------------------------
def _build_reference_app(session_factory) -> FastAPI:
    """最小参考应用：异常 → 403，模拟正式 API 的租户校验接线方式。"""
    app = FastAPI()

    @app.exception_handler(TenantAccessError)
    async def _tenant_error_handler(_request, exc: TenantAccessError):  # noqa: ANN001
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.get("/stores/{store_id}")
    def read_store(store_id: int, x_org_id: int = Header(..., alias="X-Org-Id")):
        # 说明：真实系统由认证层从登录态构造 TenantContext；此处用受信 header 模拟。
        ctx = TenantContext(organization_id=x_org_id)
        with session_factory() as s:
            obj = _StoreRepo(s, ctx).get(store_id)
            if obj is None:
                raise HTTPException(status_code=404, detail="not found")
            return {"id": obj.id, "name": obj.name, "organization_id": obj.organization_id}

    return app


def test_http_cross_tenant_returns_403(session_factory) -> None:
    client = TestClient(_build_reference_app(session_factory))

    # 同租户 → 200
    ok = client.get("/stores/10", headers={"X-Org-Id": "1"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["id"] == 10

    # 跨租户越权 → 403（核心验收点）
    denied = client.get("/stores/20", headers={"X-Org-Id": "1"})
    assert denied.status_code == 403, denied.text
    assert "跨租户" in denied.json()["detail"]

    # 访问不存在 → 404（存在性与越权可区分）
    missing = client.get("/stores/999", headers={"X-Org-Id": "1"})
    assert missing.status_code == 404, missing.text
