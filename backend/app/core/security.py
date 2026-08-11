"""敏感字段加密 + 密码哈希 + JWT。

Fernet：api_key / 平台密码等可逆加密。
bcrypt：登录密码单向哈希。
JWT：多账号会话令牌。
"""

from __future__ import annotations

import base64
import hashlib
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

import bcrypt
import jwt
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings

ENCRYPTED_PREFIX = "enc::"
MASK = "********"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", re.IGNORECASE)
JWT_ALGORITHM = "HS256"
TOKEN_EXPIRE_DAYS = 7


@lru_cache
def _fernet() -> Fernet:
    digest = hashlib.sha256(settings.secret_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(plain: str | None) -> str:
    if not plain:
        return ""
    if plain.startswith(ENCRYPTED_PREFIX):
        return plain
    token = _fernet().encrypt(plain.encode("utf-8")).decode("utf-8")
    return f"{ENCRYPTED_PREFIX}{token}"


def decrypt(cipher: str | None) -> str:
    if not cipher:
        return ""
    if not cipher.startswith(ENCRYPTED_PREFIX):
        return cipher
    try:
        return _fernet().decrypt(cipher[len(ENCRYPTED_PREFIX) :].encode()).decode()
    except InvalidToken:
        return ""


def mask(value: str | None) -> str:
    plain = decrypt(value)
    if not plain:
        return ""
    if len(plain) <= 4:
        return MASK
    return f"{MASK}{plain[-4:]}"


def is_mask(value: str | None) -> bool:
    return bool(value) and value.startswith(MASK)


def is_valid_email(email: str | None) -> bool:
    return bool(email and EMAIL_RE.match(email.strip()))


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(
            password.encode("utf-8"), password_hash.encode("utf-8")
        )
    except (ValueError, TypeError):
        return False


def create_access_token(*, user_id: int, email: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "email": email,
        "exp": now + timedelta(days=TOKEN_EXPIRE_DAYS),
        "iat": now,
    }
    return jwt.encode(payload, settings.secret_key, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    return jwt.decode(token, settings.secret_key, algorithms=[JWT_ALGORITHM])
