"""发布账号与发布任务。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin, UTCDateTime
from app.models.enums import TaskStatus


class PublishAccount(Base, IdMixin, TimestampMixin):
    """一个平台可以配多个账号（矩阵号）。

    credentials 里的敏感字段由 app.core.security 加密后存放，
    具体需要哪些字段由各平台 Publisher 的 credential_schema() 声明，
    前端配置页据此动态渲染表单。
    """

    __tablename__ = "publish_accounts"

    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    credentials: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    # 平台级默认发布选项：分区、话题、是否原创、定时等
    options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    remark: Mapped[str] = mapped_column(String(512), default="", nullable=False)

    last_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # unknown / valid / invalid
    last_check_result: Mapped[str] = mapped_column(
        String(32), default="unknown", nullable=False
    )


class PublishTask(Base, IdMixin, TimestampMixin):
    """一篇文章 × 一个平台账号 = 一条发布任务。"""

    __tablename__ = "publish_tasks"

    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    article_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    status: Mapped[str] = mapped_column(
        String(32), default=TaskStatus.PENDING, nullable=False, index=True
    )
    # 本次发布的定制内容：改标题、加话题、选分区等，为空则用文章原始内容
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    result_url: Mapped[str] = mapped_column(String(1024), default="", nullable=False)
    result_detail: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    logs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )

    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    scheduled_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class PublishedArticleLink(Base, IdMixin, TimestampMixin):
    """当前用户各发文账号已成功发布的文章链接索引，供 GEO 引用匹配。"""

    __tablename__ = "published_article_links"

    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    article_id: Mapped[int] = mapped_column(Integer, default=0, nullable=False, index=True)
    publish_task_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    # publish=发布任务自动 | manual=手动添加 | account_sync=账号一键更新
    source: Mapped[str] = mapped_column(String(32), default="publish", nullable=False)
    title: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    normalized_url: Mapped[str] = mapped_column(
        String(1024), nullable=False, index=True
    )
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
