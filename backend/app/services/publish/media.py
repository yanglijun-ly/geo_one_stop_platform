"""发文封面相关的本地文件辅助。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.core.config import BACKEND_DIR
from app.services.publish.base import PublishContext

UPLOAD_DIR = BACKEND_DIR / "data" / "uploads"


def resolve_cover(ctx: PublishContext) -> str:
    """封面优先用本次发送配置，其次用账号默认，再退回文章自带封面。"""
    for key in ("cover_image", "cover_url"):
        value = ctx.option(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return (ctx.cover_url or "").strip()


def local_upload_path(url_or_path: str) -> Path | None:
    """把 /uploads/xxx.jpg 或绝对路径解析成磁盘文件；远程 http 地址返回 None。"""
    value = (url_or_path or "").strip()
    if not value:
        return None
    if value.startswith(("http://", "https://")):
        return None
    if value.startswith("/uploads/"):
        path = UPLOAD_DIR / value.rsplit("/", 1)[-1]
        return path if path.is_file() else None
    path = Path(value)
    if path.is_file():
        return path
    return None


def option_list(ctx: PublishContext, key: str) -> list[str]:
    """checkboxes 字段的值是 list[str]，兼容误传成逗号分隔字符串。"""
    raw: Any = ctx.option(key, [])
    if isinstance(raw, list):
        return [str(item) for item in raw if item]
    if isinstance(raw, str) and raw.strip():
        return [part.strip() for part in raw.split(",") if part.strip()]
    return []
