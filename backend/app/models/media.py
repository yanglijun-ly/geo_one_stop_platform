"""用户图片库：正文配图与封面。"""

from __future__ import annotations

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin
from app.models.enums import MediaKind


class MediaAsset(Base, IdMixin, TimestampMixin):
    __tablename__ = "media_assets"

    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(
        String(32), default=MediaKind.ILLUSTRATION, nullable=False, index=True
    )
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    remark: Mapped[str] = mapped_column(String(512), default="", nullable=False)
