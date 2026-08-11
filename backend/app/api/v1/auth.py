"""认证 API：注册 / 登录 / 当前用户。"""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import CurrentUser, SessionDep
from app.core.exceptions import AppError, AuthError
from app.core.security import (
    create_access_token,
    hash_password,
    is_valid_email,
    verify_password,
)
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserOut
from app.services import tenant

router = APIRouter(prefix="/auth", tags=["认证"])


def _token_response(user: User) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(user_id=user.id, email=user.email),
        user=UserOut.model_validate(user),
    )


@router.post("/register", response_model=TokenResponse, status_code=201)
async def register(session: SessionDep, payload: RegisterRequest) -> TokenResponse:
    email = payload.email.strip().lower()
    if not is_valid_email(email):
        raise AppError("邮箱格式不正确")

    existing = await session.execute(select(User).where(User.email == email))
    if existing.scalar_one_or_none() is not None:
        raise AppError("该邮箱已注册")

    user_count = int(
        (await session.execute(select(func.count()).select_from(User))).scalar_one()
    )
    is_first = user_count == 0

    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        display_name=(payload.display_name or "").strip() or email.split("@")[0],
        is_active=True,
    )
    session.add(user)
    await session.flush()

    # 首用户先认领孤儿数据，再补种缺失通道/模型，避免 UNIQUE(user_id, channel) 冲突
    if is_first:
        await tenant.backfill_orphans(session, user.id)
    await tenant.provision_user(session, user.id)

    await session.commit()
    await session.refresh(user)
    return _token_response(user)


@router.post("/login", response_model=TokenResponse)
async def login(session: SessionDep, payload: LoginRequest) -> TokenResponse:
    email = payload.email.strip().lower()
    result = await session.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise AuthError("邮箱或密码错误")
    if not user.is_active:
        raise AuthError("账号已停用")
    return _token_response(user)


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> User:
    return user
