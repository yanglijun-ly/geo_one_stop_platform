"""文章与提示词模板。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import JSON, Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin
from app.models.enums import ArticleStatus, PromptScene


class PromptTemplate(Base, IdMixin, TimestampMixin):
    """系统提示词 + 用户提示词模板。

    user_prompt 里可以写 {topic}、{keywords} 这类占位符，
    生成时由 PromptBuilder 用变量表填充。
    内置模板 user_id 为 NULL（全站共享）；用户自定义模板归属对应用户。
    """

    __tablename__ = "prompt_templates"

    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    scene: Mapped[str] = mapped_column(
        String(32), default=PromptScene.ARTICLE, nullable=False, index=True
    )
    system_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    user_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    description: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    # 内置模板：允许复制，不允许删除
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # 同一场景下有且仅有一个默认模板
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    variables: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)


class Article(Base, IdMixin, TimestampMixin):
    __tablename__ = "articles"

    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)  # Markdown
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=ArticleStatus.DRAFT, nullable=False, index=True
    )
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    cover_url: Mapped[str] = mapped_column(String(1024), default="", nullable=False)

    # 生成溯源：用了哪个模板、哪个模型、什么参数、渲染后的完整提示词
    prompt_template_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    gen_meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    word_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class ArticleVersion(Base, IdMixin, TimestampMixin):
    """每次 AI 重写或用户手动保存都留一版，便于回滚对比。"""

    __tablename__ = "article_versions"

    article_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    title: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # manual / ai_generate / ai_polish
    change_source: Mapped[str] = mapped_column(
        String(32), default="manual", nullable=False
    )
    note: Mapped[str] = mapped_column(String(512), default="", nullable=False)
