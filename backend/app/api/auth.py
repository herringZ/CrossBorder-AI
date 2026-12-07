"""P2.8-01 Web 身份 API：注册 / 登录 / 刷新 / 登出 / 当前用户 / 改密 / 密码重置 / 接受邀请。

前缀 ``/api/v1/auth``。错误体统一 ``{"detail":..., "code":...}``（IdentityError 处理器映射）。
访问令牌 ``Authorization: Bearer <access>``。刷新令牌仅用于 ``POST /refresh``，不能访问受保护资源。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.user import User
from app.security.deps import get_current_user
from app.services.auth_service import AuthService
from app.services.organization_service import OrganizationService

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class RegisterIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=256)
    invite_token: str | None = Field(default=None, max_length=128)
    display_name: str | None = Field(default=None, max_length=120)


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=256)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=2048)


class LogoutIn(BaseModel):
    refresh_token: str | None = Field(default=None, max_length=2048)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class PasswordResetRequestIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)


class PasswordResetConfirmIn(BaseModel):
    reset_token: str = Field(min_length=1, max_length=512)
    new_password: str = Field(min_length=1, max_length=256)


class AcceptInviteIn(BaseModel):
    invite_token: str = Field(min_length=1, max_length=128)


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _user_agent(request: Request) -> str | None:
    return request.headers.get("user-agent")


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)) -> dict:
    return AuthService(db).register(
        email=body.email,
        password=body.password,
        invite_token=body.invite_token,
        display_name=body.display_name,
    )


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)) -> dict:
    return AuthService(db).login(
        email=body.email,
        password=body.password,
        client_ip=_client_ip(request),
        user_agent=_user_agent(request),
    )


@router.post("/refresh")
def refresh(body: RefreshIn, request: Request, db: Session = Depends(get_db)) -> dict:
    return AuthService(db).refresh(
        refresh_token=body.refresh_token,
        client_ip=_client_ip(request),
        user_agent=_user_agent(request),
    )


@router.post("/logout")
def logout(body: LogoutIn, request: Request, db: Session = Depends(get_db)) -> dict:
    # L4（P2.9-05）：传入 Authorization 头，使当前访问令牌 jti 立即失效（撤销到其 exp）。
    return AuthService(db).logout(
        refresh_token=body.refresh_token,
        authorization=request.headers.get("authorization"),
    )


@router.get("/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return AuthService(db).me(user)


@router.post("/change-password")
def change_password(
    body: ChangePasswordIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return AuthService(db).change_password(
        user_id=int(user.id),
        current_password=body.current_password,
        new_password=body.new_password,
    )


@router.post("/password-reset/request", status_code=202)
def password_reset_request(
    body: PasswordResetRequestIn, request: Request, db: Session = Depends(get_db)
) -> dict:
    return AuthService(db).request_password_reset(
        email=body.email, client_ip=_client_ip(request)
    )


@router.post("/password-reset/confirm")
def password_reset_confirm(body: PasswordResetConfirmIn, db: Session = Depends(get_db)) -> dict:
    return AuthService(db).confirm_password_reset(
        reset_token=body.reset_token, new_password=body.new_password
    )


@router.post("/accept-invite")
def accept_invite(
    body: AcceptInviteIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return OrganizationService(db).accept_invite(
        user_id=int(user.id), token=body.invite_token
    )
