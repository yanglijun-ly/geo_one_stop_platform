"""发布账号 / 任务 / 平台能力描述。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import PublishPlatform


class CredentialField(BaseModel):
    """平台凭据 / 发布选项表单的字段描述，前端据此动态渲染。

    checkboxes 是多选框组（可多选也可全不选），值为 list[str]；
    image 是图片上传，值为上传接口返回的地址；
    datetime 是定时时间，值为 ISO 8601 字符串。
    """

    key: str
    label: str
    type: Literal[
        "text",
        "password",
        "textarea",
        "select",
        "switch",
        "number",
        "checkboxes",
        "image",
        "datetime",
    ] = "text"
    required: bool = False
    placeholder: str = ""
    help_text: str = ""
    options: list[dict[str, str]] = Field(default_factory=list)
    default: Any = None
    # 标记为敏感字段，落库加密、回显脱敏
    secret: bool = False


class PlatformInfo(BaseModel):
    """平台能力清单。"""

    platform: str
    name: str
    icon: str = ""
    # api / browser / mock
    auth_mode: str = "mock"
    implemented: bool = False
    max_title_length: int = 0
    supports_markdown: bool = True
    supports_cover: bool = False
    supports_tags: bool = False
    supports_schedule: bool = False
    # 需要在配置页点「登录」弹浏览器，而不是手填 Cookie
    requires_browser_login: bool = False
    supports_draft: bool = False
    notes: str = ""
    credential_fields: list[CredentialField] = Field(default_factory=list)
    option_fields: list[CredentialField] = Field(default_factory=list)


class PublishAccountCreate(BaseModel):
    platform: PublishPlatform
    name: str = Field(min_length=1, max_length=128)
    credentials: dict[str, Any] = Field(default_factory=dict)
    options: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    remark: str = ""


class PublishAccountUpdate(BaseModel):
    name: str | None = None
    credentials: dict[str, Any] | None = None
    options: dict[str, Any] | None = None
    enabled: bool | None = None
    remark: str | None = None


class PublishAccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    platform: str
    name: str
    credentials: dict[str, Any]  # 敏感字段已脱敏
    options: dict[str, Any]
    enabled: bool
    remark: str
    last_checked_at: datetime | None
    last_check_result: str
    created_at: datetime
    updated_at: datetime


class PublishTargetItem(BaseModel):
    platform: PublishPlatform
    account_id: int | None = None
    # 覆盖文章默认内容：{"title": "...", "tags": [...], "category": "..."}
    payload: dict[str, Any] = Field(default_factory=dict)


class PublishDispatchRequest(BaseModel):
    """「去发送」：一篇文章一次性投递到多个平台。"""

    article_id: int
    targets: list[PublishTargetItem] = Field(min_length=1)
    scheduled_at: datetime | None = None


class PublishTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    article_id: int
    platform: str
    account_id: int | None
    status: str
    payload: dict[str, Any]
    result_url: str
    result_detail: dict[str, Any]
    error_message: str
    logs: list[dict[str, Any]]
    retry_count: int
    scheduled_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class PublishPreview(BaseModel):
    """发送前的适配预览：让用户看到内容在目标平台会被怎么改。"""

    platform: str
    title: str
    content: str
    warnings: list[str] = Field(default_factory=list)
