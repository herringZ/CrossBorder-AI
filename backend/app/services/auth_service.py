"""P2.8-01 Web 身份生产化：注册 / 登录 / 令牌刷新 / 登出 / 改密 / 密码重置。

安全要点：
- **JWT 明确 iss/aud/sub/exp/typ/jti**；访问令牌 ``typ=access``（MCP 设备令牌仍为 ``user``），
  刷新令牌 ``typ=refresh`` 且**不可**用于访问受保护资源（见 security/auth.py）。
- 访问令牌内含 ``epo``（auth_epoch）：改密/登出全部会话后递增 epoch，旧访问令牌即时失效。
- **刷新令牌轮换**：一次性；存 HMAC Hash + family_id；检测重放即整族撤销。
- 登录失败限制（账号锁定）+ 登录/重置限流（fail-closed，见 rate_limit.auth_rate_limit）。
- 密码 scrypt 加盐哈希，永不回显明文；密码重置令牌一次性、短时、仅存 Hash。
- 授予性动作（注册/接受邀请/改密/重置）审计 fail-closed。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from functools import lru_cache

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.auth_credentials import AuthRefreshToken, PasswordResetToken
from app.models.enums import AuditResult, MemberRole, MemberStatus, OrganizationStatus
from app.models.organization import Organization, OrganizationMember
from app.models.user import User
from app.security.errors import AuditFailedError
from app.security.identity_errors import IdentityError
from app.security.identity_tokens import (
    generate_member_ref,
    generate_opaque_token,
    hash_auth_token,
    new_jti,
    user_ref_from_id,
)
from app.security.jwt import JWTError, decode_hs256, encode_hs256
from app.security.password import hash_password, verify_password
from app.security.token_revocation import revoke_access_token
from app.services.audit_service import AuditService
from app.services.organization_service import OrganizationService
from app.services.rate_limit import auth_rate_limit


def _now() -> datetime:
    return datetime.utcnow()


def _value(v):  # noqa: ANN001
    return v.value if hasattr(v, "value") else v


def _normalize_email(email: str | None) -> str:
    return (email or "").strip().lower()


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    """用于「用户不存在」时的等耗时校验，减少账号枚举时序差。"""
    return hash_password("dummy-password-for-timing-equalization")


class AuthService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.settings = get_settings()
        self.audit = AuditService(session)
        self.orgs = OrganizationService(session)

    # ------------------------------------------------------------------ #
    # 审计
    # ------------------------------------------------------------------ #
    def _audit_or_fail(self, action: str, **kwargs) -> None:  # noqa: ANN003
        try:
            self.audit.record(action, result=AuditResult.SUCCESS, **kwargs)
        except Exception as exc:  # noqa: BLE001
            self.session.rollback()
            raise AuditFailedError("审计写入失败") from exc

    def _audit_event(self, action: str, *, result=AuditResult.SUCCESS, **kwargs) -> None:  # noqa: ANN003
        try:
            self.audit.record(action, result=result, **kwargs)
            self.session.commit()
        except Exception:  # noqa: BLE001
            self.session.rollback()

    # ------------------------------------------------------------------ #
    # 校验辅助
    # ------------------------------------------------------------------ #
    def _validate_password(self, password: str) -> None:
        if not isinstance(password, str) or len(password) < int(self.settings.password_min_length):
            raise IdentityError(
                f"密码长度至少 {self.settings.password_min_length} 位",
                code="weak_password",
                status_code=400,
            )

    def _get_user_by_email(self, email: str) -> User | None:
        return self.session.execute(
            select(User).where(User.email == email)
        ).scalar_one_or_none()

    def _memberships(self, user_id: int) -> list[tuple[OrganizationMember, Organization]]:
        return list(
            self.session.execute(
                select(OrganizationMember, Organization)
                .join(Organization, OrganizationMember.organization_id == Organization.id)
                .where(
                    OrganizationMember.user_id == int(user_id),
                    OrganizationMember.status == MemberStatus.ACTIVE,
                    Organization.status == OrganizationStatus.ACTIVE,
                )
                .order_by(Organization.id)
            ).all()
        )

    def _active_org(self, user_id: int) -> tuple[Organization | None, str | None]:
        rows = self._memberships(user_id)
        if len(rows) == 1:
            member, org = rows[0]
            return org, _value(member.role)
        return None, None

    # ------------------------------------------------------------------ #
    # 令牌签发
    # ------------------------------------------------------------------ #
    def _sign_access(self, user: User, *, org_id: int | None, role: str | None) -> str:
        secret = self.settings.auth_jwt_secret
        if not secret:
            raise IdentityError("服务端未配置 JWT 密钥", code="identity_unavailable", status_code=503)
        now = int(time.time())
        claims: dict = {
            "sub": str(int(user.id)),
            "typ": "access",
            "aud": self.settings.web_token_aud,
            "jti": new_jti(),
            "iat": now,
            "nbf": now,
            "exp": now + int(self.settings.web_access_token_ttl_seconds),
            "epo": int(getattr(user, "auth_epoch", 0) or 0),
        }
        if self.settings.auth_jwt_issuer:
            claims["iss"] = self.settings.auth_jwt_issuer
        if org_id is not None:
            claims["org"] = int(org_id)
        if role:
            claims["role"] = role
        return encode_hs256(claims, secret)

    def _create_refresh(self, user: User, *, family_id: str | None) -> tuple[str, AuthRefreshToken]:
        secret = self.settings.auth_jwt_secret
        if not secret:
            raise IdentityError("服务端未配置 JWT 密钥", code="identity_unavailable", status_code=503)
        now = int(time.time())
        ttl = int(self.settings.refresh_token_ttl_seconds)
        jti = new_jti()
        claims: dict = {
            "sub": str(int(user.id)),
            "typ": "refresh",
            "aud": self.settings.web_token_aud,
            "jti": jti,
            "iat": now,
            "nbf": now,
            "exp": now + ttl,
            "epo": int(getattr(user, "auth_epoch", 0) or 0),
        }
        if self.settings.auth_jwt_issuer:
            claims["iss"] = self.settings.auth_jwt_issuer
        token = encode_hs256(claims, secret)
        row = AuthRefreshToken(
            user_id=int(user.id),
            token_hash=hash_auth_token(token),
            family_id=family_id or generate_opaque_token(16),
            jti=jti,
            issued_at=_now(),
            expires_at=_now() + timedelta(seconds=ttl),
        )
        self.session.add(row)
        self.session.flush()
        return token, row

    def _issue_tokens(self, user: User) -> dict:
        org, role = self._active_org(user.id)
        org_id = int(org.id) if org is not None else None
        access = self._sign_access(user, org_id=org_id, role=role)
        refresh_token, _row = self._create_refresh(user, family_id=None)
        rows = self._memberships(user.id)
        # 持久化刷新令牌记录（否则随请求会话关闭而回滚，无法轮换/撤销）。
        self.session.commit()
        return {
            "access_token": access,
            "refresh_token": refresh_token,
            "token_type": "Bearer",
            "expires_in": int(self.settings.web_access_token_ttl_seconds),
            "refresh_expires_in": int(self.settings.refresh_token_ttl_seconds),
            "user": {
                "user_ref": user_ref_from_id(int(user.id)),
                "email": user.email,
                "display_name": user.display_name,
            },
            "active_org": (
                {"org_ref": org.slug, "name": org.name, "role": role}
                if org is not None
                else None
            ),
            "orgs": [
                {"org_ref": o.slug, "name": o.name, "role": _value(m.role), "status": _value(o.status)}
                for m, o in rows
            ],
        }

    # ------------------------------------------------------------------ #
    # 注册（邀请制优先 / 可配置开放注册）
    # ------------------------------------------------------------------ #
    def register(
        self,
        *,
        email: str,
        password: str,
        invite_token: str | None = None,
        display_name: str | None = None,
    ) -> dict:
        email_n = _normalize_email(email)
        if not email_n or "@" not in email_n:
            raise IdentityError("邮箱非法", code="invalid_request", status_code=400)
        self._validate_password(password)
        if self._get_user_by_email(email_n) is not None:
            raise IdentityError("邮箱已注册", code="email_exists", status_code=409)

        if invite_token:
            invite = self.orgs.find_valid_invite(invite_token)
            if str(invite.email).strip().lower() != email_n:
                raise IdentityError("邀请邮箱与注册邮箱不匹配", code="invite_email_mismatch", status_code=403)
            user = User(
                email=email_n,
                password_hash=hash_password(password),
                display_name=(display_name or None),
                is_active=True,
            )
            self.session.add(user)
            self.session.flush()
            self.orgs.activate_membership_from_invite(invite, user, actor_user_id=int(user.id))
            self._audit_or_fail(
                "identity.registered",
                actor_user_id=int(user.id),
                object_type="user",
                object_id=user_ref_from_id(int(user.id)),
                organization_id=int(invite.organization_id),
                detail={"org_id": int(invite.organization_id), "via": "invite"},
            )
            self.session.commit()
            self.session.refresh(user)
            return self._issue_tokens(user)

        if str(self.settings.registration_mode).strip().lower() == "open":
            user = User(
                email=email_n,
                password_hash=hash_password(password),
                display_name=(display_name or None),
                is_active=True,
            )
            self.session.add(user)
            self.session.flush()
            # 开放注册：创建个人组织，注册者成为 owner（保证用户始终有可用于工作的租户）。
            org = Organization(
                name=(display_name or email_n.split("@")[0]),
                slug=self.orgs._unique_slug(display_name or email_n.split("@")[0]),
                status=OrganizationStatus.ACTIVE,
                created_by_user_id=int(user.id),
                updated_by_user_id=int(user.id),
            )
            self.session.add(org)
            self.session.flush()
            self.session.add(
                OrganizationMember(
                    organization_id=int(org.id),
                    user_id=int(user.id),
                    member_ref=generate_member_ref(),
                    role=MemberRole.OWNER,
                    status=MemberStatus.ACTIVE,
                    joined_at=_now(),
                )
            )
            self._audit_or_fail(
                "identity.registered",
                actor_user_id=int(user.id),
                object_type="user",
                object_id=user_ref_from_id(int(user.id)),
                organization_id=int(org.id),
                detail={"org_ref": org.slug, "via": "open"},
            )
            self.session.commit()
            self.session.refresh(user)
            return self._issue_tokens(user)

        raise IdentityError("注册需要有效的邀请令牌", code="invite_required", status_code=403)

    # ------------------------------------------------------------------ #
    # 登录
    # ------------------------------------------------------------------ #
    def login(
        self, *, email: str, password: str, client_ip: str | None = None, user_agent: str | None = None
    ) -> dict:
        email_n = _normalize_email(email)
        auth_rate_limit("login", email_n)
        if client_ip:
            auth_rate_limit("login_ip", client_ip)
        now = _now()
        user = self._get_user_by_email(email_n)
        if user is None:
            verify_password(password, _dummy_hash())  # 等耗时，降低枚举
            self._audit_event(
                "identity.login_failed",
                actor_user_id=None,
                object_type="user",
                result=AuditResult.FAILURE,
                detail={"reason": "invalid_credentials", "client_ip": client_ip},
            )
            raise IdentityError("邮箱或密码错误", code="invalid_credentials", status_code=401)
        if not user.is_active:
            raise IdentityError("账号已停用", code="account_disabled", status_code=403)
        if user.locked_until is not None and user.locked_until > now:
            raise IdentityError("账号已锁定，请稍后再试", code="account_locked", status_code=429)
        if not verify_password(password, user.password_hash):
            self._register_login_failure(user)
            raise IdentityError("邮箱或密码错误", code="invalid_credentials", status_code=401)

        user.failed_login_count = 0
        user.locked_until = None
        user.last_login_at = now
        self.session.commit()
        self._audit_event(
            "identity.login_succeeded",
            actor_user_id=int(user.id),
            object_type="user",
            detail={"client_ip": client_ip, "user_agent": user_agent},
        )
        return self._issue_tokens(user)

    def _register_login_failure(self, user: User) -> None:
        user.failed_login_count = int(user.failed_login_count or 0) + 1
        max_attempts = int(self.settings.login_max_failed_attempts)
        locked = False
        if user.failed_login_count >= max_attempts:
            user.locked_until = _now() + timedelta(seconds=int(self.settings.login_lockout_seconds))
            locked = True
        self.session.commit()
        self._audit_event(
            "identity.login_failed",
            actor_user_id=int(user.id),
            object_type="user",
            result=AuditResult.FAILURE,
            detail={"reason": "invalid_credentials", "locked": locked},
        )
        if locked:
            raise IdentityError("账号已锁定，请稍后再试", code="account_locked", status_code=429)

    # ------------------------------------------------------------------ #
    # 刷新（轮换 + 重放检测）
    # ------------------------------------------------------------------ #
    def _decode_refresh(self, token: str) -> dict:
        secret = self.settings.auth_jwt_secret
        if not secret:
            raise IdentityError("服务端未配置 JWT 密钥", code="identity_unavailable", status_code=503)
        try:
            claims = decode_hs256(
                token,
                secret,
                algorithm=self.settings.auth_jwt_algorithm,
                leeway=self.settings.auth_leeway_seconds,
                issuer=self.settings.auth_jwt_issuer,
                audience=self.settings.accepted_audiences,
            )
        except JWTError as exc:
            raise IdentityError("刷新令牌无效", code="invalid_token", status_code=401) from exc
        if claims.get("typ") != "refresh":
            raise IdentityError("令牌类型错误", code="invalid_token", status_code=401)
        return claims

    def refresh(self, *, refresh_token: str, client_ip: str | None = None, user_agent: str | None = None) -> dict:
        auth_rate_limit("refresh", client_ip or "unknown")
        claims = self._decode_refresh(refresh_token)
        row = self.session.execute(
            select(AuthRefreshToken).where(
                AuthRefreshToken.token_hash == hash_auth_token(refresh_token)
            )
        ).scalar_one_or_none()
        now = _now()
        if row is None:
            raise IdentityError("刷新令牌无效", code="invalid_token", status_code=401)
        if row.revoked_at is not None:
            # 重放/复用：撤销整族，fail-closed。
            self.session.execute(
                update(AuthRefreshToken)
                .where(
                    AuthRefreshToken.family_id == row.family_id,
                    AuthRefreshToken.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            self.session.commit()
            self._audit_event(
                "identity.refresh_reuse_detected",
                actor_user_id=int(row.user_id),
                object_type="auth_refresh_token",
                object_id=row.jti,
                result=AuditResult.DENIED,
                detail={"family_id": row.family_id},
            )
            raise IdentityError("刷新令牌已失效", code="token_revoked", status_code=401)
        if row.expires_at <= now:
            raise IdentityError("刷新令牌已过期", code="token_expired", status_code=401)
        user = self.session.get(User, int(row.user_id))
        if user is None or not user.is_active:
            raise IdentityError("用户无效", code="invalid_token", status_code=401)
        epo = claims.get("epo")
        if epo is not None and int(epo) != int(getattr(user, "auth_epoch", 0) or 0):
            raise IdentityError("刷新令牌已失效", code="token_revoked", status_code=401)

        # 轮换：撤销旧行并签发新刷新令牌（同族）
        new_refresh, new_row = self._create_refresh(user, family_id=row.family_id)
        row.revoked_at = now
        row.replaced_by_jti = new_row.jti
        org, role = self._active_org(user.id)
        access = self._sign_access(
            user, org_id=(int(org.id) if org is not None else None), role=role
        )
        self.session.commit()
        rows = self._memberships(user.id)
        return {
            "access_token": access,
            "refresh_token": new_refresh,
            "token_type": "Bearer",
            "expires_in": int(self.settings.web_access_token_ttl_seconds),
            "refresh_expires_in": int(self.settings.refresh_token_ttl_seconds),
            "active_org": (
                {"org_ref": org.slug, "name": org.name, "role": role}
                if org is not None
                else None
            ),
            "orgs": [
                {"org_ref": o.slug, "name": o.name, "role": _value(m.role), "status": _value(o.status)}
                for m, o in rows
            ],
        }

    # ------------------------------------------------------------------ #
    # 登出
    # ------------------------------------------------------------------ #
    def logout(self, *, refresh_token: str | None, authorization: str | None = None) -> dict:
        # L4（P2.9-05）：登出即时失效访问令牌 —— 读取 Authorization 头中的访问令牌 jti，
        # 写入撤销黑名单直到其 exp（改密/重置仍经 auth_epoch 全量失效）。无访问令牌则仅吊销 refresh。
        access_revoked = False
        if authorization:
            from app.security.auth import extract_bearer_token

            token = extract_bearer_token(authorization)
            if token:
                try:
                    claims = decode_hs256(
                        token,
                        self.settings.auth_jwt_secret,
                        algorithm=self.settings.auth_jwt_algorithm,
                        leeway=self.settings.auth_leeway_seconds,
                        issuer=self.settings.auth_jwt_issuer,
                        audience=self.settings.accepted_audiences,
                    )
                    jti = claims.get("jti")
                    exp = claims.get("exp")
                    if jti and exp is not None:
                        ttl = int(float(exp) - time.time())
                        if ttl > 0 and bool(getattr(self.settings, "web_logout_revoke_access_token", True)):
                            revoke_access_token(str(jti), ttl)
                            access_revoked = True
                except (JWTError, ValueError, TypeError):
                    # 令牌非法/过期：无需吊销（本已不可用）。登出仍成功。
                    pass
        if refresh_token:
            row = self.session.execute(
                select(AuthRefreshToken).where(
                    AuthRefreshToken.token_hash == hash_auth_token(refresh_token)
                )
            ).scalar_one_or_none()
            if row is not None and row.revoked_at is None:
                row.revoked_at = _now()
                self.session.commit()
                self._audit_event(
                    "identity.logout",
                    actor_user_id=int(row.user_id),
                    object_type="auth_refresh_token",
                    object_id=row.jti,
                )
        return {"status": "logged_out", "access_token_revoked": access_revoked}

    # ------------------------------------------------------------------ #
    # 当前用户
    # ------------------------------------------------------------------ #
    def me(self, user: User) -> dict:
        rows = self._memberships(user.id)
        org, role = self._active_org(user.id)
        return {
            "user": {
                "user_ref": user_ref_from_id(int(user.id)),
                "email": user.email,
                "display_name": user.display_name,
                "is_active": bool(user.is_active),
            },
            "active_org": (
                {"org_ref": org.slug, "name": org.name, "role": role} if org is not None else None
            ),
            "orgs": [
                {"org_ref": o.slug, "name": o.name, "role": _value(m.role), "status": _value(o.status)}
                for m, o in rows
            ],
        }

    # ------------------------------------------------------------------ #
    # 修改密码（撤销所有会话）
    # ------------------------------------------------------------------ #
    def change_password(self, *, user_id: int, current_password: str, new_password: str) -> dict:
        user = self.session.get(User, int(user_id))
        if user is None or not user.is_active:
            raise IdentityError("用户无效", code="unauthorized", status_code=401)
        if not verify_password(current_password, user.password_hash):
            raise IdentityError("当前密码不正确", code="invalid_credentials", status_code=400)
        self._validate_password(new_password)
        self._set_new_password(user, new_password)
        self._audit_or_fail(
            "identity.password_changed",
            actor_user_id=int(user.id),
            object_type="user",
            object_id=user_ref_from_id(int(user.id)),
            detail={"sessions_revoked": True},
        )
        self.session.commit()
        return {"status": "password_changed", "sessions_revoked": True}

    def _set_new_password(self, user: User, new_password: str) -> None:
        user.password_hash = hash_password(new_password)
        user.password_changed_at = _now()
        user.auth_epoch = int(getattr(user, "auth_epoch", 0) or 0) + 1
        user.failed_login_count = 0
        user.locked_until = None
        # 撤销全部刷新令牌
        self.session.execute(
            update(AuthRefreshToken)
            .where(
                AuthRefreshToken.user_id == int(user.id),
                AuthRefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=_now())
        )

    # ------------------------------------------------------------------ #
    # 密码重置
    # ------------------------------------------------------------------ #
    def request_password_reset(self, *, email: str, client_ip: str | None = None) -> dict:
        email_n = _normalize_email(email)
        auth_rate_limit("password_reset", email_n)
        if client_ip:
            auth_rate_limit("password_reset_ip", client_ip)
        user = self._get_user_by_email(email_n)
        reset_token = None
        if user is not None:
            # 作废该用户历史未用令牌
            self.session.execute(
                update(PasswordResetToken)
                .where(
                    PasswordResetToken.user_id == int(user.id),
                    PasswordResetToken.used_at.is_(None),
                )
                .values(used_at=_now())
            )
            reset_token = generate_opaque_token(32)
            self.session.add(
                PasswordResetToken(
                    user_id=int(user.id),
                    token_hash=hash_auth_token(reset_token),
                    expires_at=_now()
                    + timedelta(seconds=int(self.settings.password_reset_token_ttl_seconds)),
                )
            )
            self._audit_event(
                "identity.password_reset_requested",
                actor_user_id=int(user.id),
                object_type="user",
                object_id=user_ref_from_id(int(user.id)),
                detail={"client_ip": client_ip},
            )
            self.session.commit()
        # 统一响应，避免账号枚举；仅在非生产且配置开启时回传 token（便于测试/无邮件环境）。
        payload = {"status": "accepted", "detail": "如果该邮箱存在，重置指引已发送。"}
        if reset_token and self.settings.password_reset_return_token:
            payload["reset_token"] = reset_token
        return payload

    def confirm_password_reset(self, *, reset_token: str, new_password: str) -> dict:
        self._validate_password(new_password)
        row = self.session.execute(
            select(PasswordResetToken).where(
                PasswordResetToken.token_hash == hash_auth_token(str(reset_token or "").strip())
            )
        ).scalar_one_or_none()
        now = _now()
        if row is None or row.used_at is not None or row.expires_at <= now:
            raise IdentityError("重置令牌无效或已过期", code="invalid_reset_token", status_code=400)
        user = self.session.get(User, int(row.user_id))
        if user is None or not user.is_active:
            raise IdentityError("用户无效", code="invalid_reset_token", status_code=400)
        self._set_new_password(user, new_password)
        row.used_at = now
        self._audit_or_fail(
            "identity.password_reset_completed",
            actor_user_id=int(user.id),
            object_type="user",
            object_id=user_ref_from_id(int(user.id)),
            detail={"sessions_revoked": True},
        )
        self.session.commit()
        return {"status": "password_reset", "sessions_revoked": True}
