"""台湾站买家 PII 服务（加密存储、脱敏、访问控制+审计、导出/删除、到期清理）。

设计约束（P2-002）：
- PII 仅经本 Service 访问；每次读取/导出/删除写 audit_logs（不写 PII 明文）。
- 租户隔离复用 TenantScopedRepository；`get_by_id` 跨租户 -> TenantAccessError(403)。
- 90 天到期：删除或永久去标识化（清空加密 PII 字段并标记状态）。
- **不持久化含 PII 的物流标签**：提供 `forbidden_label_columns()` 供测试/巡检断言。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.enums import AuditResult, PIIStatus
from app.models.pii import OrderBuyerPII
from app.repositories.pii import PiiRepository
from app.security.errors import AuthorizationError
from app.security.tenant import TenantAccessError, TenantContext
from app.services.audit_service import AuditService

logger = logging.getLogger(__name__)

# 允许读取 PII 明文（非脱敏）的受控角色；其余角色一律只能拿脱敏数据。
_RAW_PII_ROLES = ("owner", "admin")

# 物流标签/面单类字段名（含 PII）——任何表都不得持久化（避免误伤 machine_label 等普通字段）
_FORBIDDEN_LABEL_HINTS = ("awb", "waybill", "shipping_label", "shipping_pdf", "label_pdf", "package_label")


def forbidden_label_columns(metadata) -> list[str]:
    """返回模型中疑似“物流标签/面单”字段（应为空）。"""
    hits: list[str] = []
    for table in metadata.tables.values():
        for col in table.columns:
            name = col.name.lower()
            if any(hint in name for hint in _FORBIDDEN_LABEL_HINTS):
                hits.append(f"{table.name}.{col.name}")
    return hits


def mask_name(value: str | None) -> str | None:
    if not value:
        return value
    if len(value) <= 1:
        return "*"
    return value[0] + "*" * (len(value) - 1)


def mask_phone(value: str | None) -> str | None:
    if not value:
        return value
    if len(value) <= 3:
        return "*" * len(value)
    return "*" * (len(value) - 3) + value[-3:]


def mask_address(value: str | None) -> str | None:
    if not value:
        return value
    head = value[:6]
    return head + "****"


def mask_pii(data: dict) -> dict:
    return {
        **data,
        "buyer_name": mask_name(data.get("buyer_name")),
        "buyer_phone": mask_phone(data.get("buyer_phone")),
        "buyer_address": mask_address(data.get("buyer_address")),
    }


def _to_dict(obj: OrderBuyerPII) -> dict:
    return {
        "id": obj.id,
        "organization_id": obj.organization_id,
        "store_id": obj.store_id,
        "external_order_id": obj.external_order_id,
        "region": obj.region,
        "buyer_name": obj.buyer_name,
        "buyer_phone": obj.buyer_phone,
        "buyer_address": obj.buyer_address,
        "status": obj.status.value if hasattr(obj.status, "value") else obj.status,
        "collected_at": obj.collected_at.isoformat() if obj.collected_at else None,
        "retention_expire_at": (
            obj.retention_expire_at.isoformat() if obj.retention_expire_at else None
        ),
    }


class PiiService:
    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context
        self.repo = PiiRepository(session, context)
        self.audit = AuditService(session)

    def get_by_id(self, pii_id: int) -> OrderBuyerPII | None:
        """内部专用：按主键返回 ORM 对象（含明文）。对外展示/接口应使用 `get_by_order(masked=True)`。"""
        try:
            obj = self.repo.get(pii_id)
        except TenantAccessError:
            self.audit.record(
                "pii.access_denied",
                organization_id=self.context.organization_id,
                actor_user_id=self.context.user_id,
                object_type="order_buyer_pii",
                object_id=pii_id,
                result=AuditResult.DENIED,
            )
            raise
        if obj is not None:
            self.audit.record(
                "pii.read",
                organization_id=self.context.organization_id,
                actor_user_id=self.context.user_id,
                object_type="order_buyer_pii",
                object_id=obj.id,
                detail={"external_order_id": obj.external_order_id, "masked": False},
            )
        return obj

    def get_by_order(
        self,
        store_id: int,
        external_order_id: str,
        *,
        masked: bool = True,
        purpose: str | None = None,
    ) -> dict | None:
        """按订单读取买家 PII。

        - **默认 `masked=True`（脱敏）**：任何同租户身份均可获取脱敏数据。
        - 读取明文（`masked=False`）仅限显式内部场景：要求 `role ∈ owner/admin` 且必须提供
          `purpose`；违规抛 `AuthorizationError`(403) 并写拒绝审计；明文访问写审计（不含明文）。
        """
        obj = self.repo.get_by_order(store_id, external_order_id)
        if obj is None:
            return None

        if not masked:
            if self.context.role not in _RAW_PII_ROLES:
                self.audit.record(
                    "pii.access_denied",
                    organization_id=self.context.organization_id,
                    actor_user_id=self.context.user_id,
                    object_type="order_buyer_pii",
                    object_id=obj.id,
                    result=AuditResult.DENIED,
                    detail={
                        "external_order_id": external_order_id,
                        "reason": "raw_pii_requires_privileged_role",
                    },
                )
                raise AuthorizationError("读取 PII 明文需要 owner/admin 角色")
            if not purpose or not str(purpose).strip():
                raise AuthorizationError("读取 PII 明文需提供审计用途 purpose")

        self.audit.record(
            "pii.read",
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            object_type="order_buyer_pii",
            object_id=obj.id,
            detail={
                "external_order_id": external_order_id,
                "masked": masked,
                "purpose": purpose if not masked else None,
            },
        )
        data = _to_dict(obj)
        return mask_pii(data) if masked else data

    def export_subject_pii(self, store_id: int, external_order_id: str) -> dict | None:
        """数据主体导出（Taiwan PDPA 查阅/导出请求）。"""
        obj = self.repo.get_by_order(store_id, external_order_id)
        if obj is None:
            return None
        self.audit.record(
            "pii.export",
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            object_type="order_buyer_pii",
            object_id=obj.id,
            detail={"external_order_id": external_order_id},
        )
        return _to_dict(obj)

    def delete_subject_pii(self, store_id: int, external_order_id: str) -> bool:
        """数据主体删除（清除加密 PII 字段并标记 PURGED）。"""
        obj = self.repo.get_by_order(store_id, external_order_id)
        if obj is None:
            return False
        obj.buyer_name = None
        obj.buyer_phone = None
        obj.buyer_address = None
        obj.status = PIIStatus.PURGED
        obj.deidentified_at = datetime.utcnow()
        self.session.flush()
        self.audit.record(
            "pii.delete",
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            object_type="order_buyer_pii",
            object_id=obj.id,
            detail={"external_order_id": external_order_id},
        )
        return True


class PiiRetentionService:
    """到期 PII 清理/去标识化（供 Celery Beat 定时任务调用）。"""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.audit = AuditService(session)

    def run_cleanup(
        self,
        *,
        now: datetime | None = None,
        mode: str | None = None,
        batch_size: int | None = None,
    ) -> dict:
        settings = get_settings()
        now = now or datetime.utcnow()
        mode = (mode or settings.pii_cleanup_mode).lower()
        if mode not in ("deidentify", "purge"):
            raise ValueError(f"非法清理模式: {mode}")

        # 生产禁用开关（fail-safe）：必须显式开启 + 法务确认凭据齐备才允许自动清理真实 PII。
        enabled = bool(settings.pii_cleanup_enabled)
        legal_ack = (settings.pii_legal_ack or "").strip()
        if not enabled or not legal_ack:
            reasons: list[str] = []
            if not enabled:
                reasons.append("PII_CLEANUP_ENABLED is not true")
            if not legal_ack:
                reasons.append("PII_LEGAL_ACK missing (legal confirmation required)")
            if settings.app_env.strip().lower() in ("production", "prod") and not legal_ack:
                reasons.append("production requires PII_LEGAL_ACK")
            reason = "; ".join(reasons)
            logger.warning("PII cleanup skipped (no-op): %s", reason)
            self.audit.record(
                "pii.cleanup_skipped",
                organization_id=None,
                object_type="order_buyer_pii",
                detail={"reason": reason, "mode": mode},
            )
            self.session.flush()
            return {
                "mode": mode,
                "processed": 0,
                "skipped": True,
                "reason": reason,
            }

        limit = batch_size or settings.pii_cleanup_batch_size

        stmt = (
            select(OrderBuyerPII)
            .where(
                OrderBuyerPII.status == PIIStatus.ACTIVE,
                OrderBuyerPII.retention_expire_at <= now,
            )
            .order_by(OrderBuyerPII.retention_expire_at)
            .limit(limit)
        )
        rows = list(self.session.execute(stmt).scalars().all())

        per_org: dict[int, int] = {}
        for row in rows:
            row.buyer_name = None
            row.buyer_phone = None
            row.buyer_address = None
            row.status = (
                PIIStatus.DEIDENTIFIED if mode == "deidentify" else PIIStatus.PURGED
            )
            row.deidentified_at = now
            per_org[row.organization_id] = per_org.get(row.organization_id, 0) + 1

        self.session.flush()
        for org_id, count in per_org.items():
            self.audit.record(
                "pii.retention_cleanup",
                organization_id=org_id,
                object_type="order_buyer_pii",
                detail={"mode": mode, "count": count, "as_of": now.isoformat()},
            )
        return {"mode": mode, "processed": len(rows), "by_organization": per_org}


def build_retention_expire_at(collected_at: datetime | None = None) -> datetime:
    """计算保留到期时间（collected_at + pii_retention_days）。"""
    base = collected_at or datetime.utcnow()
    return base + timedelta(days=get_settings().pii_retention_days)
