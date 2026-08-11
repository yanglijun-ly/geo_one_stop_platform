"""API 依赖：会话 + 当前登录用户。"""

from __future__ import annotations

from typing import Annotated

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.exceptions import AuthError
from app.core.security import decode_access_token
from app.models.user import User

SessionDep = Annotated[AsyncSession, Depends(get_session)]

_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    session: SessionDep,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_bearer)
    ] = None,
) -> User:
    if credentials is None or not credentials.credentials:
        raise AuthError("未登录或令牌缺失")
    try:
        payload = decode_access_token(credentials.credentials)
    except jwt.PyJWTError as exc:
        raise AuthError("令牌无效或已过期") from exc

    sub = payload.get("sub")
    try:
        user_id = int(sub)
    except (TypeError, ValueError) as exc:
        raise AuthError("令牌无效") from exc

    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise AuthError("用户不存在或已停用")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
