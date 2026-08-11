"""浏览器类发布器的公共基类。

这三个平台都没有面向个人的公开发文 API，但它们的网页后台自己在调一套内部
HTTP 接口。所以这里的策略是：用 Playwright 维持登录态，投递时优先用
context.request 直接打那套内部接口（快、稳、不依赖页面 DOM），
接口对不上时再回落到页面操作。两条路都走不通就截图存证。

登录采用半自动：自动填好账号密码并点登录，滑块 / 短信验证码留给用户手动过，
检测到登录成功就把登录态写进 persistent context 目录，之后无头复用。
"""

from __future__ import annotations

import abc
import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from playwright.async_api import BrowserContext, Page

from app.core.logging import logger
from app.schemas.publish import CredentialField
from app.services.browser import (
    clear_profile,
    has_profile,
    persistent_page,
    safe_key,
    take_screenshot,
)
from app.services.publish.base import (
    AdaptedContent,
    LoginState,
    PublishContext,
    Publisher,
    PublishResult,
)
from app.services.publish.html import ZHIHU_PROFILE, HtmlProfile, convert
from app.services.publish.link_fetch import (
    append_public_link,
    filter_public_links,
    normalize_public_url,
)


class PlatformApiError(RuntimeError):
    """平台内部接口返回了业务失败，触发回落到页面操作。"""


@dataclass
class FetchedPublishedLink:
    url: str
    title: str = ""


class BrowserPublisher(Publisher):
    auth_mode = "browser"
    requires_browser_login = True
    supports_draft = True

    # 子类填：登录页、登录后用来验证登录态的页面
    login_url: str = ""
    home_url: str = ""
    # 检测到这个选择器出现即视为已登录（作为 URL 判断之外的补充）
    logged_in_selector: str = ""
    # 该平台的富文本能力，决定 Markdown 转 HTML 后怎么降级
    html_profile: HtmlProfile = ZHIHU_PROFILE
    # True=账密登录；False=手机号+验证码（只自动填手机号，验证码留给用户）
    login_with_password: bool = True
    # 发文编辑页（DOM 投递用）
    editor_url: str = ""
    title_selectors: tuple[str, ...] = (
        "input[placeholder*='标题']",
        "textarea[placeholder*='标题']",
        "input[name='title']",
    )
    body_selectors: tuple[str, ...] = (
        "div.ql-editor",
        "div[contenteditable='true']",
        ".ProseMirror",
        ".editor-content",
        "#editor",
    )
    draft_button_selectors: tuple[str, ...] = (
        "button:has-text('存草稿')",
        "button:has-text('保存草稿')",
        "button:has-text('存为草稿')",
        "text=存草稿",
        "text=保存草稿",
    )
    publish_button_selectors: tuple[str, ...] = (
        "button:has-text('发布')",
        "button:has-text('发表')",
        "button:has-text('提交')",
        "text=发布",
    )
    # 抓取已发文章链接：内容管理页 + URL 正则（子类可覆盖）
    content_list_urls: tuple[str, ...] = ()
    published_link_patterns: tuple[str, ...] = ()
    # 进入内容管理页后优先点击「已发布」类 Tab（SPA 后台）
    published_list_tab_selectors: tuple[str, ...] = ()

    def adapt(self, ctx: PublishContext) -> AdaptedContent:
        """三个平台的编辑器都只吃 HTML，统一在这里转换并按平台白名单降级。

        没有走基类那套 Markdown 降级：那是给纯文本平台用的，
        对富文本编辑器来说转成 HTML 才是正解。
        """
        warnings: list[str] = []

        title = ctx.payload.get("title") or ctx.title or "未命名文章"
        if len(title) > self.max_title_length:
            warnings.append(
                f"标题超出 {self.name} 限制（{self.max_title_length} 字），已截断"
            )
            title = title[: self.max_title_length]

        source = ctx.payload.get("content") or ctx.content
        html, html_warnings = convert(source, self.html_profile)

        if ctx.tags and not self.supports_tags:
            warnings.append(f"{self.name} 不支持标签，标签将被忽略")

        return AdaptedContent(
            title=title, content=html, warnings=warnings + html_warnings
        )

    def profile_key(self, account_id: int | None) -> str:
        """按 平台+账号 隔离，支持同平台配多个矩阵号。"""
        return safe_key("publish", self.platform, account_id or 0)

    def credential_fields(self) -> list[CredentialField]:
        fields = [
            CredentialField(
                key="username",
                label="账号",
                type="text",
                required=True,
                placeholder="手机号 / 邮箱",
                help_text=(
                    "点「登录」时会自动填入登录页。"
                    + (
                        "验证码和滑块需要你手动过一下。"
                        if self.login_with_password
                        else "该平台为验证码登录：会自动填手机号，短信验证码需你手动完成。"
                    )
                ),
            )
        ]
        if self.login_with_password:
            fields.append(
                CredentialField(
                    key="password",
                    label="密码",
                    type="password",
                    required=True,
                    secret=True,
                    help_text="加密存储，仅用于自动填写登录表单。",
                )
            )
        else:
            fields.append(
                CredentialField(
                    key="password",
                    label="密码（可选）",
                    type="password",
                    required=False,
                    secret=True,
                    help_text="若平台同时支持密码登录可填写；验证码登录可留空。",
                )
            )
        return fields

    # ---------------- 登录表单选择器 ----------------
    # 三家都默认落在扫码/短信登录，得先切到密码登录这个 tab。
    # 按顺序试，命中第一个可见的就用它；页面改版时优先来这里调。
    password_tab_selectors: tuple[str, ...] = ()
    username_selector: str = "input[name='username']"
    password_selector: str = "input[type='password']"
    submit_selectors: tuple[str, ...] = ("button[type='submit']",)

    async def prepare_login_page(self, page: Page) -> None:
        """打开登录入口后的预处理（切 tab、点右上角登录等）。默认无操作。"""
        return None

    async def switch_to_password_tab(self, page: Page) -> bool:
        for selector in self.password_tab_selectors:
            try:
                tab = page.locator(selector).first
                if await tab.is_visible(timeout=2000):
                    await tab.click()
                    await page.wait_for_timeout(800)
                    return True
            except Exception:  # noqa: BLE001 切不过去就按当前表单继续试
                continue
        return False

    async def fill_login_form(self, page: Page, username: str, password: str) -> None:
        """填好登录表单。账密模式会切到密码登录；验证码模式只填手机号。"""
        if self.login_with_password and password:
            await self.switch_to_password_tab(page)
            await page.locator(self.username_selector).first.fill(username, timeout=15_000)
            password_box = page.locator(self.password_selector).first
            await password_box.fill(password, timeout=15_000)

            for selector in self.submit_selectors:
                try:
                    button = page.locator(selector).first
                    if await button.is_visible(timeout=2000):
                        await button.click()
                        return
                except Exception:  # noqa: BLE001
                    continue
            await password_box.press("Enter")
            return

        # 验证码登录：尽量把手机号填进可见输入框
        phone_selectors = (
            self.username_selector,
            "input[type='tel']",
            "input[placeholder*='手机']",
            "input[placeholder*='手机号']",
            "input[name='mobile']",
            "input[name='phone']",
        )
        filled = False
        for selector in phone_selectors:
            try:
                box = page.locator(selector).first
                if await box.is_visible(timeout=2_000):
                    await box.fill(username, timeout=10_000)
                    filled = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if not filled:
            raise RuntimeError("找不到手机号输入框，请在弹出的浏览器里手动输入")

    @abc.abstractmethod
    async def detect_login(self, context: BrowserContext, page: Page) -> bool:
        """判断当前是否已登录。"""

    # ---------------- 登录流程 ----------------

    @asynccontextmanager
    async def session(
        self, account_id: int | None, *, headless: bool = True
    ) -> AsyncIterator[tuple[BrowserContext, Page]]:
        async with persistent_page(
            self.profile_key(account_id), headless=headless
        ) as pair:
            yield pair

    async def login(
        self, account_id: int, credentials: dict[str, Any], *, wait_seconds: int = 300
    ) -> LoginState:
        """有头打开登录页，自动填账密，等用户过验证后确认登录成功。"""
        username = str(credentials.get("username") or "").strip()
        password = str(credentials.get("password") or "")
        if not username:
            return LoginState(False, "请先填写账号再点登录")
        if self.login_with_password and not password:
            return LoginState(False, "请先填写密码再点登录")

        key = self.profile_key(account_id)
        try:
            async with self.session(account_id, headless=False) as (context, page):
                await page.goto(
                    self.login_url, wait_until="domcontentloaded", timeout=60_000
                )

                if await self._safe_detect(context, page):
                    return LoginState(True, f"{self.name} 之前的登录态仍然有效")

                try:
                    await self.prepare_login_page(page)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"[{key}] 打开登录入口失败: {exc}")

                try:
                    await self.fill_login_form(page, username, password)
                    filled = True
                except Exception as exc:  # noqa: BLE001 填表失败不影响手动登录
                    filled = False
                    logger.warning(f"[{key}] 自动填写登录表单失败: {exc}")

                wait_hint = (
                    "请手动完成滑块/短信验证码"
                    if not self.login_with_password or not password
                    else "请手动完成滑块/验证码"
                )
                logger.info(
                    f"[{key}] 等待登录完成，最长 {wait_seconds}s"
                    f"（自动填表{'成功' if filled else '失败，请手动输入'}；{wait_hint}）"
                )

                deadline = time.monotonic() + wait_seconds
                while time.monotonic() < deadline:
                    await self.on_login_wait_tick(context, page)
                    if await self._safe_detect(context, page):
                        # 多等一会，并回首页再验一次，避免刚过验证码时 cookie 还不齐
                        await page.wait_for_timeout(3000)
                        try:
                            await page.goto(
                                self.home_url or self.login_url,
                                wait_until="domcontentloaded",
                                timeout=45_000,
                            )
                            await page.wait_for_timeout(2000)
                            await self.prepare_publish_session(context, page)
                        except Exception:  # noqa: BLE001 跳转失败仍用 cookie 判断
                            pass
                        if await self._safe_detect(context, page):
                            return LoginState(
                                True,
                                f"{self.name} 登录成功，登录态已保存，之后发文无需再登录",
                            )
                    if page.is_closed():
                        return LoginState(False, "浏览器被关闭，登录未完成")
                    await asyncio.sleep(2)

                shot = await take_screenshot(page, key, "login_timeout")
                hint = "" if filled else "（自动填表失败，需要手动输入账号密码）"
                return LoginState(
                    False, f"等待登录超时，{self.name} 未检测到登录态{hint}", shot
                )
        except Exception as exc:  # noqa: BLE001 统一转成可读结果
            logger.exception(f"[{key}] 打开登录页失败: {exc}")
            return LoginState(False, f"打开登录页失败：{exc}")

    async def check_login(
        self, account_id: int, credentials: dict[str, Any]
    ) -> LoginState:
        """无头检测登录态。没登录过就别开浏览器了，直接说需要登录。"""
        key = self.profile_key(account_id)
        if not has_profile(key):
            return LoginState(False, f"还没登录过 {self.name}，请点「登录」")

        try:
            async with self.session(account_id, headless=True) as (context, page):
                await page.goto(
                    self.home_url or self.login_url,
                    wait_until="domcontentloaded",
                    timeout=45_000,
                )
                # 等首屏头像区渲染，避免未登录入口尚未出现时误判
                await page.wait_for_timeout(1500)
                if await self._safe_detect(context, page):
                    return LoginState(True, f"{self.name} 登录态有效")
                return LoginState(False, f"{self.name} 登录态已失效，请重新登录")
        except Exception as exc:  # noqa: BLE001
            return LoginState(False, f"检测登录态失败：{exc}")

    async def logout(self, account_id: int) -> None:
        await clear_profile(self.profile_key(account_id))

    async def _activate_published_list_tab(self, page: Page) -> None:
        for selector in self.published_list_tab_selectors:
            try:
                tab = page.locator(selector).first
                if await tab.is_visible(timeout=2_000):
                    await tab.click(timeout=5_000)
                    await page.wait_for_timeout(1500)
                    return
            except Exception:  # noqa: BLE001
                continue

    async def _collect_links_from_dom(
        self, page: Page, patterns: list[str]
    ) -> list[dict[str, str]]:
        exclude_parts = [
            "/edit",
            "/draft",
            "preview_article",
            "addarticle",
            "articleeditor",
            "read-editor",
            "/write",
            "upload-manager",
            "builder/rc/edit",
        ]
        return await page.evaluate(
            """({ patterns, excludeParts }) => {
                const seen = new Set();
                const out = [];
                const regs = patterns.map((p) => new RegExp(p, 'i'));
                const isExcluded = (href) => {
                    const lower = (href || '').toLowerCase();
                    return excludeParts.some((part) => lower.includes(part));
                };
                for (const a of document.querySelectorAll('a[href]')) {
                    const href = a.href || '';
                    if (!href.startsWith('http')) continue;
                    if (isExcluded(href)) continue;
                    if (!regs.some((re) => re.test(href))) continue;
                    const norm = href.split('#')[0].split('?')[0];
                    if (seen.has(norm)) continue;
                    seen.add(norm);
                    let title = (a.innerText || a.textContent || '').trim();
                    if (!title || title.length < 2) {
                        const row = a.closest('tr, li, .item, .article-item, .content-item');
                        if (row) {
                            title = (row.innerText || '').trim().split('\\n')[0] || '';
                        }
                    }
                    out.push({ url: norm, title: title.slice(0, 200) });
                }
                return out;
            }""",
            {"patterns": patterns, "excludeParts": exclude_parts},
        )

    async def fetch_published_links(self, ctx: PublishContext) -> list[dict[str, str]]:
        """从平台内容管理页抓取已发布文章链接。默认走 DOM 扫描。"""
        key = self.profile_key(ctx.account_id)
        if not has_profile(key):
            return []

        patterns = [p for p in self.published_link_patterns if p]
        if not patterns:
            return []

        list_urls = [u for u in self.content_list_urls if u] or (
            [self.home_url] if self.home_url else []
        )
        if not list_urls:
            return []

        collected: list[dict[str, str]] = []
        seen: set[str] = set()

        async with self.session(ctx.account_id, headless=True) as (context, page):
            try:
                await page.goto(
                    self.home_url or self.login_url,
                    wait_until="domcontentloaded",
                    timeout=60_000,
                )
                await page.wait_for_timeout(1500)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[{key}] 打开首页失败，跳过链接抓取: {exc}")
                return []

            if not await self._safe_detect(context, page):
                logger.warning(f"[{key}] 登录态无效，跳过链接抓取")
                return []

            for list_url in list_urls:
                try:
                    await page.goto(
                        list_url, wait_until="domcontentloaded", timeout=60_000
                    )
                    await page.wait_for_timeout(3000)
                    await self._activate_published_list_tab(page)
                    items = await self._collect_links_from_dom(page, patterns)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"[{key}] 抓取 {list_url} 失败: {exc}")
                    continue

                for item in filter_public_links(items or [], patterns):
                    append_public_link(
                        collected,
                        seen,
                        url=item["url"],
                        title=item.get("title", ""),
                        patterns=patterns,
                    )

        logger.info(f"[{key}] 抓取已发链接 {len(collected)} 条")
        return collected

    async def _safe_detect(self, context: BrowserContext, page: Page) -> bool:
        """页面还在跳转时 detect 可能抛错，这里当作"未登录"继续等。"""
        try:
            return await self.detect_login(context, page)
        except Exception:  # noqa: BLE001
            return False

    async def cookie_value(self, context: BrowserContext, name: str) -> str:
        for cookie in await context.cookies():
            if cookie.get("name") == name:
                return str(cookie.get("value") or "")
        return ""

    # ---------------- 投递骨架 ----------------

    async def publish_via_api(
        self, ctx: PublishContext, context: BrowserContext, page: Page
    ) -> PublishResult:
        """走平台内部接口投递。默认未实现，直接回落到页面操作。"""
        raise PlatformApiError(f"{self.name} 暂未接入内部发文接口")

    async def publish_via_dom(
        self, ctx: PublishContext, context: BrowserContext, page: Page
    ) -> PublishResult:
        """通用页面投递：打开编辑器 → 填标题 → 粘贴 HTML → 存草稿/发布。"""
        from app.services.publish.dom_utils import (
            click_first_visible,
            fill_first_visible,
            paste_html,
        )

        editor = self.editor_url or self.home_url
        if not editor:
            raise PlatformApiError(f"{self.name} 未配置编辑页地址")

        await page.goto(editor, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(1500)

        title = str(ctx.payload.get("title") or ctx.title or "未命名文章")
        content = str(ctx.payload.get("content") or ctx.content or "")
        if not await fill_first_visible(page, self.title_selectors, title):
            raise PlatformApiError(f"{self.name} 找不到标题输入框，页面可能已改版")
        if not await paste_html(page, self.body_selectors, content):
            raise PlatformApiError(f"{self.name} 找不到正文编辑器，页面可能已改版")

        draft = ctx.as_draft()
        buttons = self.draft_button_selectors if draft else self.publish_button_selectors
        if not await click_first_visible(page, buttons):
            # 草稿找不到时再试发布按钮，避免完全卡死
            if draft and await click_first_visible(page, self.publish_button_selectors):
                draft = False
            else:
                raise PlatformApiError(f"{self.name} 找不到提交按钮")

        await page.wait_for_timeout(2500)
        result = PublishResult(
            success=True,
            url=page.url,
            message=f"{self.name} 已{'存草稿' if draft else '提交'}（页面操作）",
            detail={"mode": "dom", "draft": draft},
        )
        result.log(f"标题={title[:40]} mode={'draft' if draft else 'publish'}")
        return result

    async def prepare_publish_session(
        self, context: BrowserContext, page: Page
    ) -> None:
        """发文前打开首页后的额外准备（子类可覆盖）。"""

    async def on_login_wait_tick(
        self, context: BrowserContext, page: Page
    ) -> None:
        """等待用户手动登录时的轮询钩子（子类可覆盖）。"""

    async def do_publish(self, ctx: PublishContext) -> PublishResult:
        key = self.profile_key(ctx.account_id)
        if not has_profile(key):
            return PublishResult(
                success=False,
                message=f"还没登录 {self.name}，请到「配置中心 → 发布平台账号」点「登录」",
            )

        async with self.session(ctx.account_id, headless=True) as (context, page):
            try:
                await page.goto(
                    self.home_url, wait_until="domcontentloaded", timeout=60_000
                )
            except Exception as exc:  # noqa: BLE001
                return PublishResult(
                    success=False, message=f"打开 {self.name} 后台失败：{exc}"
                )

            await self.prepare_publish_session(context, page)

            if not await self._safe_detect(context, page):
                shot = await take_screenshot(page, key, "not_logged_in")
                return PublishResult(
                    success=False,
                    message=f"{self.name} 登录态已失效，请到配置中心重新登录",
                    detail={"screenshot": shot},
                )

            attempts: list[dict[str, Any]] = []
            try:
                result = await self.publish_via_api(ctx, context, page)
                result.logs = [
                    {"level": "info", "message": "走平台内部接口投递"}
                ] + result.logs
                return result
            except PlatformApiError as exc:
                attempts.append({"level": "warning", "message": f"接口投递失败：{exc}"})
                logger.warning(f"[{key}] 接口投递失败，回落到页面操作: {exc}")
            except Exception as exc:  # noqa: BLE001
                attempts.append({"level": "warning", "message": f"接口投递异常：{exc}"})
                logger.exception(f"[{key}] 接口投递异常，回落到页面操作: {exc}")

            try:
                result = await self.publish_via_dom(ctx, context, page)
                result.logs = attempts + [
                    {"level": "info", "message": "接口不可用，已改用页面操作投递"}
                ] + result.logs
                return result
            except Exception as exc:  # noqa: BLE001
                shot = await take_screenshot(page, key, "publish_failed")
                logger.exception(f"[{key}] 页面操作投递也失败: {exc}")
                return PublishResult(
                    success=False,
                    message=f"{self.name} 投递失败：{exc}",
                    detail={"screenshot": shot},
                    logs=attempts
                    + [{"level": "error", "message": f"页面操作失败：{exc}"}],
                )

    async def check_credentials(self, ctx: PublishContext) -> tuple[bool, str]:
        missing = self.validate(ctx)
        if missing:
            return False, "；".join(missing)
        state = await self.check_login(ctx.account_id or 0, ctx.credentials)
        return state.logged_in, state.message
