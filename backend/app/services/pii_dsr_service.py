"""P2.6-003 SEC-P2：PII 数据主体请求（导出/删除）受控 API 服务。

复用现有能力（不新造审批/审计引擎）：
- 审批：`ApprovalService` / `ApprovalGuard`（maker-checker，申请人 != 审批人）。
- 审计：`AuditService`（写入失败 -> fail-closed `AuditFailedError` -> 503）。
- PII 读取/删除：`PiiService`（导出明文、删除并置 purged；不绕过加密与保留策略）。
- 租户隔离：`TenantScopedRepository`（`PiiDsrRepository` / `StoreService`）。

安全不变量（含 review F1–F7 修复）：
- PII 明文不进日志/审计 detail/错误信息；导出仅经一次性受控下载可见。
- 导出明文只写入受限目录（0700 dir / 0600 file），按 download_expires_at 惰性清理，
  所有失败路径删除临时文件（F2）。
- 成功审计（export_executed/delete_executed）在明文持久化前后一致的 fail-closed 语义：
  若成功审计失败 -> 删除已写文件 + 回滚，绝不留孤儿文件（F3）。
- DSR 状态机 pending→approved→executing→completed（approved 由审批单状态反映）+ 终态不可变（F4）。
- confirm_token 绑定发起 user+org+action+order，他人使用被拒（F5）。
- 按 (org,user) 限流 429（F6）。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
from datetime import datetime, timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.approval import ApprovalRequest
from app.models.enums import ApprovalStatus, AuditResult, DsrAction, DsrStatus
from app.models.pii_dsr import PiiDsrRequest
from app.repositories.pii_dsr import PiiDsrRepository
from app.security.approval import ApprovalGuard
from app.security.errors import AuditFailedError, AuthorizationError
from app.security.tenant import TenantAccessError, TenantContext
from app.services.approval_service import ApprovalService
from app.services.audit_service import AuditService
from app.services.pii_service import PiiService
from app.services.rate_limit import check_rate_limit
from app.services.store_service import StoreService

# 允许发起/审批/执行/下载的角色（契约 §1.4）
_PRIVILEGED_ROLES = ("owner", "admin")

# 终态集合（不可再流转）
_TERMINAL = {
    DsrStatus.COMPLETED,
    DsrStatus.FAILED,
    DsrStatus.EXPIRED,
    DsrStatus.CANCELLED,
}

# 导出可用数据范围（明确字段），删除范围同理；供 create 校验 scope 合法性。
_EXPORT_FIELDS = {"buyer_name", "buyer_phone", "buyer_address"}


class DsrError(RuntimeError):
    """DSR 业务错误基类。"""


class DsrConflict(DsrError):
    """状态冲突 / 重复执行 / 非法流转（HTTP 409）。"""


class DsrNotFound(DsrError):
    """DSR 请求不存在（HTTP 404）。"""


class DsrTokenInvalid(DsrError):
    """一次性 token 无效 / 已过期 / 已消费 / 非本人（HTTP 403）。"""


def _hash_token(token: str) -> str:
    """一次性 token 只存 hash（SHA-256 足够，token 本身为高熵随机）。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _token_matches(token: str | None, stored_hash: str | None) -> bool:
    if not token or not stored_hash:
        return False
    return hmac.compare_digest(_hash_token(token), stored_hash)


def _value(v):  # noqa: ANN001
    return v.value if hasattr(v, "value") else v


class PiiDsrService:
    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context
        self.repo = PiiDsrRepository(session, context)
        self.audit = AuditService(session)
        self.approvals = ApprovalService(session, context)
        self.pii = PiiService(session, context)
        self.stores = StoreService(session, context)
        self.settings = get_settings()

    # ---------- 审计（fail-closed） ----------
    def _audit_or_fail(self, action: str, *, object_id: int | None, result=AuditResult.SUCCESS, detail=None) -> None:
        """审计写入失败 -> 抛 AuditFailedError（调用方据此拒绝执行 PII 操作）。"""
        try:
            self.audit.record(
                action,
                organization_id=self.context.organization_id,
                actor_user_id=self.context.user_id,
                object_type="pii_dsr_request",
                object_id=object_id,
                result=result,
                detail=detail,
            )
        except Exception as exc:  # noqa: BLE001 - 审计失败一律 fail-closed
            self._safe_rollback()
            raise AuditFailedError("审计写入失败") from exc

    # ---------- 事务策略（OBS-1） ----------
    def _safe_rollback(self) -> None:
        """回滚当前会话；异常环境（如连接已断）下也不抛出，用于失败兜底。"""
        try:
            self.session.rollback()
        except Exception:  # noqa: BLE001 - 回滚兜底不得掩盖原始失败
            pass

    def _record_execution_failure(
        self, req_id: int, *, is_export: bool, exc: Exception
    ) -> None:
        """OBS-1 显式事务策略：执行失败 -> 先回滚原事务，再在**独立事务**置 FAILED + 记失败审计。

        安全不变量：
        - **先 `rollback()` 丢弃失败事务中的一切未提交变更**——尤其是 `delete_subject_pii`
          在 flush 后可能残留的**部分 PII 删除**（buyer_name/phone/address 已置空、status=PURGED）。
          绝不在同一失败事务里继续写、绝不 `commit()` 部分删除（避免「部分删除 + DSR=FAILED」不一致）。
        - 回滚后在干净的新事务中把 DSR 置 `FAILED` 并写 `<action>_failed`（fail-closed）。
        - 删除流程的 `delete_started` 已在**独立事务中先行提交**（见 `_execute_delete`），
          回滚不会丢失该审计，N1 顺序（started -> failed，且无 executed）得以保持。
        - 若失败状态/失败审计本身写入失败：再次回滚并抛 `AuditFailedError`（503），
          绝不伪造成功，也不静默吞掉审计失败。
        """
        self._safe_rollback()

        failed_action = "pii.export_failed" if is_export else "pii.delete_failed"
        try:
            # 回滚可能使 ORM 实例过期；用主键在干净事务中取回权威行再更新终态。
            target = self.session.get(PiiDsrRequest, req_id)
            if target is None:
                raise RuntimeError("DSR 请求在执行失败回滚后不可见")
            target.status = DsrStatus.FAILED
            target.result = {
                "error": type(exc).__name__,
                "at": datetime.utcnow().isoformat(),
            }
            self.audit.record(
                failed_action,
                organization_id=self.context.organization_id,
                actor_user_id=self.context.user_id,
                object_type="pii_dsr_request",
                object_id=target.id,
                result=AuditResult.FAILURE,
                detail={"status": "failed", "error": type(exc).__name__},
            )
            self.session.commit()
        except AuditFailedError:
            raise
        except Exception as audit_exc:  # noqa: BLE001 - 失败审计/持久化失败 -> fail-closed 503
            self._safe_rollback()
            raise AuditFailedError("审计写入失败") from audit_exc

    # ---------- 归属校验 ----------
    def _ensure_store_in_org(self, store_id: int) -> None:
        """store 必须属于当前租户（TenantScopedRepository 保证）；不存在 404，跨租户 403。"""
        store = self.stores.get_store(store_id)
        if store is None:
            raise DsrNotFound("店铺不存在")
        if int(store.organization_id) != int(self.context.organization_id):
            raise TenantAccessError("跨租户访问被拒绝")

    def _ensure_role(self) -> None:
        if self.context.role not in _PRIVILEGED_ROLES:
            raise AuthorizationError("需要 owner/admin 角色")

    def _rate_limit(self) -> None:
        check_rate_limit(
            organization_id=self.context.organization_id,
            user_id=self.context.user_id,
        )

    # ---------- 状态协调（F4） ----------
    def _reconcile_status(self, req: PiiDsrRequest) -> None:
        """审批通过后把 pending 反映为 approved（终态不变）。

        DSR 只有在其 approval 变为 approved 后才进入 approved；若已 rejected/cancelled
        则由 cancelled 处理（本批批准入口在 approvals API，reject 不在本批范围）。
        该方法在读取/执行前调用，必要时 flush+commit 使 GET 可见。
        """
        if req.status != DsrStatus.PENDING or req.approval_id is None:
            return
        approval = self.session.get(ApprovalRequest, req.approval_id)
        if approval is None:
            return
        if approval.status == ApprovalStatus.APPROVED:
            req.status = DsrStatus.APPROVED
            req.decided_at = req.decided_at or datetime.utcnow()
            self.session.flush()
            self.session.commit()
            self.session.refresh(req)
        elif approval.status in (ApprovalStatus.REJECTED, ApprovalStatus.CANCELLED):
            req.status = DsrStatus.CANCELLED
            req.decided_at = req.decided_at or datetime.utcnow()
            self.session.flush()
            self.session.commit()
            self.session.refresh(req)

    # ---------- 序列化（脱敏：无 PII 明文、无 token 明文） ----------
    def serialize(self, req: PiiDsrRequest) -> dict:
        return {
            "id": req.id,
            "organization_id": req.organization_id,
            "store_id": req.store_id,
            "external_order_id": req.external_order_id,
            "action": _value(req.action),
            "status": _value(req.status),
            "approval_id": req.approval_id,
            "requested_by_user_id": req.requested_by_user_id,
            "reason": req.reason,
            "scope": req.scope,
            "result": req.result,
            "requested_at": req.requested_at.isoformat() if req.requested_at else None,
            "decided_at": req.decided_at.isoformat() if req.decided_at else None,
            "completed_at": req.completed_at.isoformat() if req.completed_at else None,
            "expires_at": req.expires_at.isoformat() if req.expires_at else None,
            "download_expires_at": (
                req.download_expires_at.isoformat() if req.download_expires_at else None
            ),
            "has_confirm_token": bool(req.confirm_token_hash),
            "download_available": bool(req.download_token_hash),
        }

    def get(self, dsr_id: int) -> PiiDsrRequest:
        req = self.repo.get(dsr_id)  # 跨租户 -> TenantAccessError(403)；不存在 -> None
        if req is None:
            raise DsrNotFound("DSR 请求不存在")
        # F4：反映审批后的 approved 状态
        self._reconcile_status(req)
        # F2：惰性清理过期/已失效的导出临时文件
        self._lazy_cleanup(req)
        return req

    # ---------- 临时文件（F2） ----------
    def _export_dir(self) -> str:
        """受限导出目录（0700）。默认使用系统临时目录下的私有子目录（非全局可写主目录）。"""
        base = self.settings.pii_dsr_export_dir
        if base:
            d = base
        else:
            d = os.path.join(tempfile.gettempdir(), "crossborder_pii_dsr")
        os.makedirs(d, mode=0o700, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except Exception:  # noqa: BLE001 - Windows 上 chmod 语义有限，忽略
            pass
        return d

    def _export_file_path(self, req: PiiDsrRequest) -> str:
        # 文件名不含 PII；仅用 org/dsr id 命名
        name = f"dsr_export_{req.organization_id}_{req.id}.json"
        return os.path.join(self._export_dir(), name)

    def _remove_file(self, path: str | None) -> None:
        if not path:
            return
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:  # noqa: BLE001
            pass

    def _lazy_cleanup(self, req: PiiDsrRequest) -> None:
        """惰性清理：download 已过期、或请求失败/过期/取消时删除残留临时文件（F2）。"""
        if req.action != DsrAction.EXPORT:
            return
        expired = (
            req.download_expires_at is not None
            and datetime.utcnow() > req.download_expires_at
        )
        bad_state = req.status in {DsrStatus.FAILED, DsrStatus.EXPIRED, DsrStatus.CANCELLED}
        if expired or bad_state:
            path = self._export_file_path(req)
            if os.path.exists(path):
                self._remove_file(path)
            # 清理后使下载令牌失效（避免指向不存在文件的旧令牌）
            if expired and req.download_token_hash is not None:
                req.download_token_hash = None
                req.download_expires_at = None
                self.session.flush()
                self.session.commit()

    # ---------- 发起申请 ----------
    def _create(
        self,
        action: DsrAction,
        *,
        store_id: int,
        external_order_id: str,
        reason: str,
        scope: dict | None,
        idempotency_key: str | None,
    ) -> tuple[PiiDsrRequest, str | None]:
        """创建 DSR 请求（pending）并返回 (请求, confirm_token 明文)。

        幂等：同 (org, idempotency_key) 已存在则返回原请求（不签发新 token，明文不再可得）。
        """
        self._ensure_role()
        if not reason or not str(reason).strip():
            raise DsrError("必须提供明确的用途/原因")
        self._ensure_store_in_org(store_id)

        # 幂等：重复提交返回同一请求
        if idempotency_key:
            existing = self.repo.get_by_idempotency_key(idempotency_key)
            if existing is not None:
                return existing, None

        # 校验目标订单是否存在（导出/删除对象）；不存在 -> 404（不泄露跨租户）
        obj = self.pii.repo.get_by_order(store_id, external_order_id)
        if obj is None:
            raise DsrNotFound("目标订单 PII 不存在")

        # 复用 ApprovalService 创建审批单（maker-checker）。
        # 审计写入失败须 fail-closed：不创建 DSR、不执行任何 PII 操作。
        base_action = "pii.export" if action == DsrAction.EXPORT else "pii.delete"
        try:
            approval = self.approvals.create(
                base_action,
                object_type="order_buyer_pii",
                object_id=external_order_id,
                payload={
                    "store_id": store_id,
                    "external_order_id": external_order_id,
                    "action": action.value,
                    "scope": scope,
                    "reason": reason,
                },
                requested_by_user_id=self.context.user_id,
            )
        except Exception as exc:  # noqa: BLE001 - 审批/其审计失败一律 fail-closed
            try:
                self.session.rollback()
            except Exception:  # noqa: BLE001
                pass
            raise AuditFailedError("审计写入失败") from exc

        confirm_token = secrets.token_urlsafe(32)
        now = datetime.utcnow()
        req = PiiDsrRequest(
            store_id=store_id,
            external_order_id=external_order_id,
            action=action,
            status=DsrStatus.PENDING,
            approval_id=approval.id,
            requested_by_user_id=self.context.user_id,
            reason=reason,
            scope=scope,
            idempotency_key=idempotency_key,
            confirm_token_hash=_hash_token(confirm_token),
            requested_at=now,
            expires_at=now + timedelta(
                seconds=self.settings.pii_dsr_confirm_token_ttl_seconds
            ),
        )
        self.repo.add(req)
        self.session.flush()

        audit_action = (
            "pii.export_requested" if action == DsrAction.EXPORT else "pii.delete_requested"
        )
        self._audit_or_fail(
            audit_action,
            object_id=req.id,
            detail={
                "approval_id": approval.id,
                "store_id": store_id,
                "external_order_id": external_order_id,
                "scope": scope,
            },
        )
        self.session.commit()
        self.session.refresh(req)
        return req, confirm_token

    def create_export_request(
        self,
        *,
        store_id: int,
        external_order_id: str,
        reason: str,
        scope: dict | None,
        idempotency_key: str | None,
    ) -> tuple[PiiDsrRequest, str | None]:
        self._rate_limit()
        return self._create(
            DsrAction.EXPORT,
            store_id=store_id,
            external_order_id=external_order_id,
            reason=reason,
            scope=scope,
            idempotency_key=idempotency_key,
        )

    def create_deletion_request(
        self,
        *,
        store_id: int,
        external_order_id: str,
        reason: str,
        scope: dict | None,
        idempotency_key: str | None,
    ) -> tuple[PiiDsrRequest, str | None]:
        self._rate_limit()
        return self._create(
            DsrAction.DELETE,
            store_id=store_id,
            external_order_id=external_order_id,
            reason=reason,
            scope=scope,
            idempotency_key=idempotency_key,
        )

    # ---------- 二次确认并执行 ----------
    def _ensure_maker_checker(self, req: PiiDsrRequest, approval) -> None:  # noqa: ANN001
        """申请人 == 审批人 -> 403 + pii.access_denied（契约 §1.4/§1.5）。"""
        decided_by = getattr(approval, "decided_by_user_id", None)
        if decided_by is not None and req.requested_by_user_id is not None:
            if int(decided_by) == int(req.requested_by_user_id):
                self._audit_or_fail(
                    "pii.access_denied",
                    object_id=req.id,
                    result=AuditResult.DENIED,
                    detail={"reason": "maker_checker_violation", "approval_id": req.approval_id},
                )
                self.session.commit()
                raise AuthorizationError("申请人不能审批自己的请求（maker-checker）")

    def _validate_confirm_token(self, req: PiiDsrRequest, confirm_token: str | None) -> None:
        # F5：confirm_token 绑定发起 user+org+action+order，他人使用被拒
        if req.requested_by_user_id is None or self.context.user_id is None:
            raise DsrTokenInvalid("无效的确认身份")
        if int(req.requested_by_user_id) != int(self.context.user_id):
            raise DsrTokenInvalid("确认令牌与发起人不匹配")
        if int(req.organization_id) != int(self.context.organization_id):
            raise DsrTokenInvalid("确认令牌与租户不匹配")
        if not _token_matches(confirm_token, req.confirm_token_hash):
            raise DsrTokenInvalid("无效或缺失的确认令牌")
        if req.expires_at is not None and datetime.utcnow() > req.expires_at:
            raise DsrTokenInvalid("确认令牌已过期")

    # ---------- L4 并发安全：原子认领 ----------
    def _claim_for_execution(self, req_id: int) -> bool:
        """L4（P2.7-003）：原子地把 approved 条件更新为 executing（行锁/条件更新）。

        消除「删除确认并发窗口」：两个并发 confirm 只有一个能成功从 approved 原子迁移到
        executing（``UPDATE ... WHERE id=? AND org=? AND status='approved'``；MySQL InnoDB
        取行锁，SQLite 写串行化），另一个 rowcount==0 即**不再执行任何 PII 操作**。
        幂等/终态/审计由状态机与调用方按最新权威状态处理。返回是否认领成功。
        """
        result = self.session.execute(
            update(PiiDsrRequest)
            .where(
                PiiDsrRequest.id == req_id,
                PiiDsrRequest.organization_id == self.context.organization_id,
                PiiDsrRequest.status == DsrStatus.APPROVED,
            )
            .values(status=DsrStatus.EXECUTING)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    def confirm(self, dsr_id: int, *, confirm_token: str | None) -> tuple[PiiDsrRequest, str | None]:
        """审批通过后二次确认并执行导出/删除。返回 (请求, download_token 明文=仅导出)。"""
        self._ensure_role()
        self._rate_limit()
        req = self.get(dsr_id)

        # 幂等：已完成 -> 200 幂等结果（不再执行、不再签发下载 token）
        if req.status == DsrStatus.COMPLETED:
            return req, None
        if req.status == DsrStatus.EXECUTING:
            raise DsrConflict("请求正在执行中，请稍后查询")
        if req.status in _TERMINAL:
            raise DsrConflict(f"请求已处于终态 {_value(req.status)}，不可再执行")

        # F5：二次确认 token（绑定发起人）+ 短时有效
        self._validate_confirm_token(req, confirm_token)

        # 审批：复用 ApprovalGuard.ensure_approved（未通过/动作不匹配 -> 403）
        base_action = "pii.export" if req.action == DsrAction.EXPORT else "pii.delete"
        approval = ApprovalGuard(self.session, self.context).ensure_approved(
            req.approval_id, action=base_action, object_id=req.external_order_id
        )
        # maker-checker：申请人 != 审批人
        self._ensure_maker_checker(req, approval)

        # F4：pending -> approved（executing 由具体执行器在各自事务边界内设置）
        if req.status == DsrStatus.PENDING:
            req.status = DsrStatus.APPROVED
            req.decided_at = req.decided_at or datetime.utcnow()
            self.session.flush()

        # 保留执行前的稳定标识（rollback 可能使 ORM 实例过期）。
        is_export = req.action == DsrAction.EXPORT
        req_id = req.id

        # L4 并发安全：原子认领 approved -> executing（行锁/条件更新）。
        # 两个并发 confirm 只有一个能把 approved 原子改为 executing；失败者**不再执行任何 PII 操作**，
        # 按最新权威状态返回幂等结果（已完成）或 409（执行中/终态）。
        if not self._claim_for_execution(req_id):
            fresh = self.session.get(PiiDsrRequest, req_id)
            if fresh is not None:
                self.session.refresh(fresh)
                if fresh.status == DsrStatus.COMPLETED:
                    return fresh, None
                if fresh.status in _TERMINAL:
                    raise DsrConflict(
                        f"请求已处于终态 {_value(fresh.status)}，不可再执行"
                    )
                raise DsrConflict("请求正在执行中，请稍后查询")
            raise DsrConflict("请求状态已变更，请稍后查询")
        # 认领成功：内存对象同步为 executing（后续执行器仍按各自事务边界推进）。
        self.session.refresh(req)

        # 确认审计（先审计成功，再执行 PII 操作；fail-closed）
        confirmed_action = (
            "pii.export_confirmed" if req.action == DsrAction.EXPORT else "pii.delete_confirmed"
        )
        self._audit_or_fail(
            confirmed_action,
            object_id=req_id,
            detail={"approval_id": req.approval_id, "store_id": req.store_id},
        )

        download_token: str | None = None
        try:
            if is_export:
                req.status = DsrStatus.EXECUTING
                self.session.flush()
                result, download_token = self._execute_export(req)
            else:
                result = self._execute_delete(req)
        except AuditFailedError:
            # F3：成功审计失败 -> 删文件 + 回滚（不置 completed）-> fail-closed 503
            if is_export:
                self._remove_file(self._export_file_path(req))
            self._safe_rollback()
            raise
        except Exception as exc:  # noqa: BLE001 - 执行失败：先回滚，再按显式事务策略置 FAILED
            # OBS-1：绝不在 delete_subject_pii 已 flush 部分变更后先 commit 再抛错。
            # 先回滚（丢弃任何部分变更），再在独立事务置 FAILED + 记 delete_failed（fail-closed）。
            if is_export:
                self._remove_file(self._export_file_path(req))
            self._record_execution_failure(req_id, is_export=is_export, exc=exc)
            raise DsrError("执行失败，请联系管理员") from exc

        req.status = DsrStatus.COMPLETED
        req.completed_at = datetime.utcnow()
        req.result = result
        # confirm token 一次性消费（清空 hash）
        req.confirm_token_hash = None
        self.session.flush()

        # 成功审计（export_executed/delete_executed）已在 _execute_export/_execute_delete
        # 内于「明文持久化/PII 删除」阶段按 fail-closed 先后完成，此处不再重复审计。
        self.session.commit()
        self.session.refresh(req)
        return req, download_token

    # ---------- 执行：导出 ----------
    def _build_export_payload(self, req: PiiDsrRequest) -> dict:
        exported = self.pii.export_subject_pii(req.store_id, req.external_order_id)
        if exported is None:
            raise DsrNotFound("目标订单 PII 不存在")
        fields = None
        if isinstance(req.scope, dict):
            requested = req.scope.get("fields")
            if isinstance(requested, list) and requested:
                fields = [f for f in requested if f in _EXPORT_FIELDS]
        payload: dict = {}
        if fields is None:
            payload = {
                "buyer_name": exported.get("buyer_name"),
                "buyer_phone": exported.get("buyer_phone"),
                "buyer_address": exported.get("buyer_address"),
                "external_order_id": exported.get("external_order_id"),
            }
        else:
            for f in fields:
                payload[f] = exported.get(f)
            payload["external_order_id"] = exported.get("external_order_id")
        return payload

    def _execute_export(self, req: PiiDsrRequest) -> tuple[dict, str]:
        """F2/F3：受限目录 0600 写文件；成功审计在明文持久化前后 fail-closed，失败删文件。**

        顺序：构建明文(内存) → 写 0600 文件 → 成功审计(export_executed)。
        若成功审计失败：(由 _audit_or_fail 抛 AuditFailedError) → 本函数捕获？否——
        为确保「审计失败删文件」，在写文件后立即审计，审计异常时删除文件并回滚。
        """
        payload = self._build_export_payload(req)

        # 写受限文件（0600）
        path = self._export_file_path(req)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
            try:
                os.chmod(path, 0o600)
            except Exception:  # noqa: BLE001 - Windows 语义有限
                pass
        except Exception:
            self._remove_file(path)
            raise

        # 先审计成功，再视为「执行完成」——审计失败则删文件 + 回滚（F3：绝不先执行后补审计）
        executed_action = "pii.export_executed"
        try:
            self._audit_or_fail(
                executed_action,
                object_id=req.id,
                detail={
                    "status": "completed",
                    "count": 1,
                    "store_id": req.store_id,
                    "external_order_id": req.external_order_id,
                },
            )
        except Exception:
            self._remove_file(path)
            raise

        # 签发一次性 download token（≤15min 硬上限）
        ttl = min(int(self.settings.pii_dsr_download_ttl_seconds), 900)
        download_token = secrets.token_urlsafe(32)
        req.download_token_hash = _hash_token(download_token)
        req.download_expires_at = datetime.utcnow() + timedelta(seconds=ttl)

        result = {
            "count": 1,
            "fields": sorted(payload.keys() - {"external_order_id"}),
            "status": "completed",
            "at": datetime.utcnow().isoformat(),
            "download_ttl_seconds": ttl,
        }
        return result, download_token

    # ---------- 执行：删除 ----------
    def _execute_delete(self, req: PiiDsrRequest) -> dict:
        # N1：明确区分「删除开始 / 删除成功 / 删除失败」审计事件；
        #   delete_executed(completed) 必须在**实际删除成功之后**记录，绝不在删除前写「已完成」。
        # OBS-1：本方法把删除拆成「开始审计（独立提交）」与「实际删除事务」两段，
        #   使删除失败时可在 confirm 中**先回滚删除事务**（丢弃 delete_subject_pii 已 flush 的
        #   部分 PII 删除）再在独立事务置 FAILED，且不丢失 delete_started 审计（N1 顺序保持）。

        # 1) delete_started：先审计（fail-closed）——审计失败则不执行删除。
        #    在**独立事务**中提交，确保后续删除事务回滚时该「开始」事件仍持久保留。
        self._audit_or_fail(
            "pii.delete_started",
            object_id=req.id,
            detail={"store_id": req.store_id, "external_order_id": req.external_order_id},
        )
        try:
            self.session.commit()
        except Exception as commit_exc:  # noqa: BLE001 - 提交「开始」审计失败 -> fail-closed 503
            self._safe_rollback()
            raise AuditFailedError("审计写入失败") from commit_exc

        # 2) 进入 executing 后实际删除（复用 PiiService.delete_subject_pii；不绕过加密与保留策略）。
        #    该调用内部会 flush 部分变更（清空加密 PII 字段并置 PURGED）；若之后抛异常，
        #    confirm 的失败分支会先回滚本事务，绝不把这份「部分删除」commit 出去。
        req.status = DsrStatus.EXECUTING
        self.session.flush()
        deleted = self.pii.delete_subject_pii(req.store_id, req.external_order_id)
        if not deleted:
            raise DsrNotFound("目标订单 PII 不存在")

        # 3) 删除成功后再记录 delete_executed(completed)（fail-closed）：
        #    若此审计失败 -> AuditFailedError -> confirm 回滚（撤销删除）并 503，不返回成功。
        self._audit_or_fail(
            "pii.delete_executed",
            object_id=req.id,
            detail={"status": "completed", "count": 1, "store_id": req.store_id,
                    "external_order_id": req.external_order_id},
        )
        return {
            "count": 1,
            "status": "purged",
            "at": datetime.utcnow().isoformat(),
        }

    # ---------- 下载（重新鉴权 + 一次性） ----------
    def download(self, dsr_id: int, *, download_token: str | None) -> dict:
        """重新鉴权重下载导出文件：owner/admin + 同租户 + token 未过期/未消费；消费后立即失效。"""
        self._ensure_role()
        req = self.get(dsr_id)  # get 内已做 F2 惰性清理（过期/失败则删除文件并失效令牌）
        if req.action != DsrAction.EXPORT:
            raise DsrConflict("仅导出请求可下载")
        if req.status != DsrStatus.COMPLETED:
            raise DsrConflict("请求尚未成功完成，无法下载")
        if not _token_matches(download_token, req.download_token_hash):
            raise DsrTokenInvalid("无效或已消费的下载令牌")
        if req.download_expires_at is None or datetime.utcnow() > req.download_expires_at:
            # get 已惰性清理过期文件；再兜底
            self._remove_file(self._export_file_path(req))
            raise DsrTokenInvalid("下载链接已过期")

        path = self._export_file_path(req)
        if not os.path.exists(path):
            raise DsrTokenInvalid("导出文件已失效，请重新发起导出")

        # 先审计成功再读取内容（fail-closed）；detail 无明文
        self._audit_or_fail(
            "pii.export_downloaded",
            object_id=req.id,
            detail={"store_id": req.store_id, "external_order_id": req.external_order_id},
        )

        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)

        # 一次性消费：清空 token hash，并清理临时文件
        req.download_token_hash = None
        req.download_expires_at = None
        self.session.flush()
        self._remove_file(path)
        self.session.commit()
        return data
