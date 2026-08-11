"""文章 / 提示词模板的请求与响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import ArticleStatus, PromptScene


# ---------------- 提示词模板 ----------------
class PromptTemplateBase(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    scene: PromptScene = PromptScene.ARTICLE
    system_prompt: str = ""
    user_prompt: str = ""
    description: str = ""
    is_default: bool = False
    variables: list[str] = Field(default_factory=list)


class PromptTemplateCreate(PromptTemplateBase):
    pass


class PromptTemplateUpdate(BaseModel):
    name: str | None = None
    system_prompt: str | None = None
    user_prompt: str | None = None
    description: str | None = None
    is_default: bool | None = None
    variables: list[str] | None = None


class PromptTemplateOut(PromptTemplateBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    is_builtin: bool
    created_at: datetime
    updated_at: datetime


# ---------------- 文章 ----------------
class ArticleGenerateRequest(BaseModel):
    """AI 生文入参。

    三种提示词来源，优先级从高到低：
      1. 直接传 system_prompt / user_prompt（前端临时改的）
      2. 传 prompt_template_id，用该模板
      3. 都不传，用当前场景的默认模板
    """

    topic: str = Field(default="", description="主题，会填充到模板的 {topic} 占位符")
    keywords: list[str] = Field(default_factory=list)
    prompt_template_id: int | None = None
    system_prompt: str | None = None
    user_prompt: str | None = None
    variables: dict[str, Any] = Field(
        default_factory=dict, description="模板占位符的额外填充值"
    )

    llm_profile_id: int | None = Field(
        default=None, description="用哪套模型配置，留空用默认"
    )
    model: str | None = Field(
        default=None, description="临时覆盖该配置里的模型名，留空用配置自带的"
    )
    temperature: float = Field(default=0.7, ge=0, le=2)
    # 推理模型的思维链也计入这个额度，所以默认给得比普通模型宽
    max_tokens: int = Field(default=8192, ge=256, le=32768)

    save: bool = Field(default=True, description="生成后是否直接入库")


class ArticlePolishRequest(BaseModel):
    """针对已有文章做 AI 二次加工（润色 / 改写 / 扩写 / 缩写）。"""

    instruction: str = Field(min_length=1, description="改写要求")
    selection: str | None = Field(
        default=None, description="只改选中片段；为空则改全文"
    )
    llm_profile_id: int | None = None
    model: str | None = None
    temperature: float = Field(default=0.7, ge=0, le=2)


class ArticleCreate(BaseModel):
    title: str = ""
    content: str = ""
    summary: str = ""
    tags: list[str] = Field(default_factory=list)
    status: ArticleStatus = ArticleStatus.DRAFT
    cover_url: str = ""


class ArticleUpdate(BaseModel):
    title: str | None = None
    content: str | None = None
    summary: str | None = None
    tags: list[str] | None = None
    status: ArticleStatus | None = None
    cover_url: str | None = None
    save_version: bool = Field(default=False, description="是否为本次修改留存版本")
    version_note: str = ""


class ArticleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    content: str
    summary: str
    status: str
    tags: list[str]
    cover_url: str
    prompt_template_id: int | None
    gen_meta: dict[str, Any]
    word_count: int
    created_at: datetime
    updated_at: datetime


class ArticleBrief(BaseModel):
    """列表页用的精简结构，不带正文。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    summary: str
    status: str
    tags: list[str]
    word_count: int
    created_at: datetime
    updated_at: datetime


class ArticleVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    article_id: int
    version: int
    title: str
    content: str
    change_source: str
    note: str
    created_at: datetime
