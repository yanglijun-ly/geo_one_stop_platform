"""发布器抽象层。

要点：这五个平台里，只有百家号 / 今日头条有对外开放平台接口且需要资质审核，
知乎、TapTap、B 站没有公开的发文 API。所以真实实现大概率要走
Playwright 模拟登录 + 页面操作。本层把差异全部收敛到 Publisher 子类，
上层（任务调度、API、前端）只认这一个接口，后续替换实现不影响其他代码。

新增一个平台需要做的事：
  1. 继承 Publisher，填 meta / credential_fields / option_fields
  2. 实现 adapt()（内容适配）和 do_publish()（真实投递）
  3. 在 registry.py 注册
"""

from __future__ import annotations

import abc
import re
from dataclasses import dataclass, field
from typing import Any

from app.core.logging import logger
from app.schemas.publish import CredentialField, PlatformInfo


@dataclass
class PublishContext:
    """一次投递需要的全部输入。"""

    article_id: int
    title: str
    content: str  # Markdown 原文
    summary: str = ""
    tags: list[str] = field(default_factory=list)
    cover_url: str = ""
    # 浏览器类平台的登录态按账号隔离，所以投递时必须知道用的是哪个账号
    account_id: int | None = None
    credentials: dict[str, Any] = field(default_factory=dict)  # 已解密
    options: dict[str, Any] = field(default_factory=dict)
    payload: dict[str, Any] = field(default_factory=dict)  # 本次任务的覆盖项

    def option(self, key: str, default: Any = None) -> Any:
        """取配置项，优先用本次任务的覆盖值。"""
        if key in self.payload:
            return self.payload[key]
        return self.options.get(key, default)

    def as_draft(self) -> bool:
        """未显式选「存为草稿」时按直接发布处理。"""
        return str(self.option("publish_mode", "publish")) != "publish"


@dataclass
class PublishResult:
    success: bool
    url: str = ""
    detail: dict[str, Any] = field(default_factory=dict)
    message: str = ""
    logs: list[dict[str, Any]] = field(default_factory=list)

    def log(self, message: str, level: str = "info") -> None:
        self.logs.append({"level": level, "message": message})


@dataclass
class LoginState:
    """登录态检测结果。前端据此显示账号是「已登录」还是「需要登录」。"""

    logged_in: bool
    message: str = ""
    screenshot: str = ""


@dataclass
class AdaptedContent:
    """内容按平台规则适配后的结果。"""

    title: str
    content: str
    warnings: list[str] = field(default_factory=list)


def markdown_to_plain(markdown: str) -> str:
    """退化为纯文本，给不支持 Markdown 的平台用。"""
    text = markdown or ""
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    text = re.sub(r"!\[[^\]]*\]\(([^)]+)\)", r"[图片]", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[*_`>]", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


class Publisher(abc.ABC):
    """平台发布器基类。"""

    platform: str = ""
    name: str = ""
    auth_mode: str = "mock"  # api / browser / mock
    implemented: bool = False
    max_title_length: int = 100
    supports_markdown: bool = True
    supports_cover: bool = False
    supports_tags: bool = False
    supports_schedule: bool = False
    # 需要在配置页点「登录」弹浏览器，而不是手填 Cookie
    requires_browser_login: bool = False
    supports_draft: bool = False
    notes: str = ""

    def credential_fields(self) -> list[CredentialField]:
        """该平台需要用户配置哪些凭据。前端据此渲染表单。"""
        return []

    def publish_mode_field(self) -> CredentialField:
        """草稿 / 直接发布开关。默认直接发布。"""
        return CredentialField(
            key="publish_mode",
            label="提交方式",
            type="select",
            default="publish",
            options=[
                {"label": "直接发布", "value": "publish"},
                {"label": "存为草稿", "value": "draft"},
            ],
            help_text="默认直接发布；若需先到平台后台确认排版，可改成存草稿。",
        )

    async def login(
        self, account_id: int, credentials: dict[str, Any], *, wait_seconds: int = 300
    ) -> LoginState:
        """弹出浏览器完成登录，登录态持久化。仅浏览器类平台支持。"""
        return LoginState(False, f"{self.name} 不需要浏览器登录")

    async def check_login(
        self, account_id: int, credentials: dict[str, Any]
    ) -> LoginState:
        """无头检测登录态是否还有效。"""
        return LoginState(False, f"{self.name} 不支持登录态检测")

    async def logout(self, account_id: int) -> None:
        """清除本地登录态。"""
        return None

    async def fetch_published_links(self, ctx: PublishContext) -> list[dict[str, str]]:
        """从平台抓取已发布文章链接。浏览器类平台会覆盖实现。"""
        return []

    def option_fields(self) -> list[CredentialField]:
        """该平台发布时可选的参数，如分区、话题、是否原创。"""
        return []

    def info(self) -> PlatformInfo:
        return PlatformInfo(
            platform=self.platform,
            name=self.name,
            auth_mode=self.auth_mode,
            implemented=self.implemented,
            max_title_length=self.max_title_length,
            supports_markdown=self.supports_markdown,
            supports_cover=self.supports_cover,
            supports_tags=self.supports_tags,
            supports_schedule=self.supports_schedule,
            requires_browser_login=self.requires_browser_login,
            supports_draft=self.supports_draft,
            notes=self.notes,
            credential_fields=self.credential_fields(),
            option_fields=self.option_fields(),
        )

    def adapt(self, ctx: PublishContext) -> AdaptedContent:
        """把通用 Markdown 内容改造成平台能接受的形态。

        默认实现处理标题截断和 Markdown 降级，子类可覆盖以处理平台特有规则。
        """
        warnings: list[str] = []
        title = ctx.payload.get("title") or ctx.title or "未命名文章"
        if len(title) > self.max_title_length:
            warnings.append(
                f"标题超出 {self.name} 限制（{self.max_title_length} 字），已截断"
            )
            title = title[: self.max_title_length]

        content = ctx.payload.get("content") or ctx.content
        if not self.supports_markdown:
            # HTML 或 Markdown 都先压成纯文本
            from app.services.publish.html import html_to_plain

            if (content or "").lstrip().startswith("<"):
                content = html_to_plain(content)
            else:
                content = markdown_to_plain(content)
            warnings.append(f"{self.name} 不支持富文本/Markdown，已转换为纯文本")

        if ctx.tags and not self.supports_tags:
            warnings.append(f"{self.name} 不支持标签，标签将被忽略")

        return AdaptedContent(title=title, content=content, warnings=warnings)

    def validate(self, ctx: PublishContext) -> list[str]:
        """发送前的凭据完整性检查，返回缺失项说明。"""
        missing: list[str] = []
        for spec in self.credential_fields():
            if spec.required and not ctx.credentials.get(spec.key):
                missing.append(f"缺少必填凭据：{spec.label}")
        return missing

    @abc.abstractmethod
    async def do_publish(self, ctx: PublishContext) -> PublishResult:
        """真实投递逻辑，由子类实现。"""

    async def check_credentials(self, ctx: PublishContext) -> tuple[bool, str]:
        """校验账号是否可用（登录态是否过期）。默认只做字段完整性检查。"""
        missing = self.validate(ctx)
        if missing:
            return False, "；".join(missing)
        return True, "凭据字段完整（未做真实连通性验证）"

    async def publish(self, ctx: PublishContext) -> PublishResult:
        """对外统一入口：校验 → 适配 → 投递。"""
        missing = self.validate(ctx)
        if missing:
            return PublishResult(success=False, message="；".join(missing))

        adapted = self.adapt(ctx)
        ctx.payload = {
            **ctx.payload,
            "title": adapted.title,
            "content": adapted.content,
        }
        logger.info(f"[{self.platform}] 开始发布：{adapted.title}")
        result = await self.do_publish(ctx)
        if adapted.warnings:
            result.logs = [
                {"level": "warning", "message": w} for w in adapted.warnings
            ] + result.logs
        return result
