"""网易号发布器：浏览器登录 + 编辑页 DOM 投递。"""

from __future__ import annotations

import base64
import json
import mimetypes
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from playwright.async_api import BrowserContext, Frame, Page

from app.core.logging import logger
from app.models.enums import PublishPlatform
from app.schemas.publish import CredentialField
from app.services.publish.base import LoginState, PublishContext, PublishResult
from app.services.publish.browser import BrowserPublisher, PlatformApiError
from app.services.publish.dom_utils import click_first_visible, fill_first_visible
from app.services.publish.html import MEDIA_MP_PROFILE
from app.services.publish.media import local_upload_path, resolve_cover


# 新版首页：验证码通过后落到这里写入登录态（不要再跳旧 index 导致重复登录）
NEW_HOME_BASE = "https://mp.163.com/subscribe_v4/index.html#/home"
# 新版发文页：#/post/article 会进 #/layout/404；真实入口是 #/article-publish
EDITOR_BASE = "https://mp.163.com/subscribe_v4/index.html#/article-publish"
DEFAULT_WEMEDIA_ID = "W7690663108383322522"
NEW_HOME_URL = f"{NEW_HOME_BASE}?wemediaId={DEFAULT_WEMEDIA_ID}"
EDITOR_URLS = (
    EDITOR_BASE,
    f"{EDITOR_BASE}?wemediaId={DEFAULT_WEMEDIA_ID}",
)
# 登录页回调：直接回新版首页，避免落到旧站
LOGIN_REDIRECT = (
    "https://mp.163.com/login.html?url="
    + "https%3A%2F%2Fmp.163.com%2Fsubscribe_v4%2Findex.html%23%2Fhome"
    + f"%3FwemediaId%3D{DEFAULT_WEMEDIA_ID}"
)

_AUTH_COOKIE_NAMES = (
    "NTES_YD_SESS",  # 手机号登录
    "NTES_SESS",  # 邮箱登录
    "NTES_OSESS",
    "NTES_PASSPORT",  # 勾选「十天内免登录」
    "S_INFO",
    "P_INFO",  # 手机号验证码登录成功后常见（.163.com）
    "THE_INFO",
)

_REG_MOBILE_COOKIE_NAMES = (
    "l_yd_sign",
    "THE_LAST_LOGIN_MOBILE",
)

_COVER_LAYOUT_LABEL = {
    "three": "三图",
    "single": "单图",
    "large": "大图",
    "auto": "自动",
}

_DECLARATION_LABEL = {
    "ai": "内容由AI生成",
    "original": "个人原创，仅供参考",
    "network": "取材网络，谨慎辨别",
    "fiction": "虚构演绎，仅供娱乐",
}

# 正文/封面图床：multipart + from=neteasecode_mp
PICUPLOAD_API = "https://mp.163.com/api/v3/upload/picupload"
PICUPLOAD_FROM = "neteasecode_mp"

_IMG_SRC_RE = re.compile(
    r"""<img\b[^>]*?\bsrc=["']([^"']+)["']""", flags=re.IGNORECASE
)
_IMG_TAG_RE = re.compile(
    r"""<img\b[^>]*?\bsrc=["']([^"']+)["'][^>]*/?>""", flags=re.IGNORECASE
)


def _sniff_image(data: bytes) -> tuple[str, str]:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:2] == b"\xff\xd8":
        return "jpg", "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return "jpg", "image/jpeg"


def _is_netease_cdn(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(
        k in host
        for k in (
            "dingyue.ws.126.net",
            "nosdn.127.net",
            "nos.netease.com",
            "126.net",
            "163.com",
        )
    ) and not host.endswith("mp.163.com")


def _normalize_netease_img_url(url: str) -> str:
    value = (url or "").strip()
    if value.startswith("//"):
        value = "https:" + value
    if value.startswith("http://"):
        value = "https://" + value[len("http://") :]
    return value

_LOGGED_IN_UI = (
    "text=内容管理",
    "text=发布",
    "text=创作中心",
    "text=数据中心",
    "text=退出登录",
    "text=图文",
    "text=新版首页",
    "text=首页",
)


class NeteasePublisher(BrowserPublisher):
    platform = PublishPlatform.NETEASE
    name = "网易号"
    implemented = True
    login_with_password = False
    max_title_length = 64
    supports_markdown = True
    supports_cover = True
    notes = (
        "验证码登录。短信通过后须等到新版后台菜单真正出现（如「内容管理」），"
        "且地址栏稳定在 mp.163.com 非 login 页；仅短暂闪到首页不算登录成功。"
        "有「十天内免登录」请勾选，以便 Cookie 可持久落盘；请勿立刻关窗。"
        "图文：正文图会经工具栏「图片」正式上传（粘贴 HTML 图不算）；"
        "封面选「自动」时依赖正文已有图；单图/三图/大图需另传封面。"
    )

    login_url = LOGIN_REDIRECT
    home_url = NEW_HOME_URL
    editor_url = EDITOR_BASE
    content_list_urls = (
        "https://mp.163.com/subscribe_v4/index.html#/layout/article-preview",
    )
    published_link_patterns = (r"www\.163\.com/dy/article/",)
    published_list_tab_selectors = (
        "text=已发布",
        "text=发布成功",
        ".tab-item:has-text('已发布')",
    )
    html_profile = MEDIA_MP_PROFILE

    title_selectors = (
        "textarea[placeholder*='请输入标题']",
        "textarea[placeholder*='标题']",
        ".newtitle-container textarea",
        "input[placeholder*='请输入标题']",
        "input[placeholder*='标题']",
        ".post-editor-title input",
        ".post-title input",
    )
    body_selectors = (
        ".public-DraftEditor-content[contenteditable='true']",
        "div.public-DraftEditor-content",
        ".ProseMirror",
        ".ql-editor",
        "div.ne-editor-body",
        "div[contenteditable='true']",
        ".editor-content",
    )
    draft_button_selectors = (
        ".post-footer__container-left-save",
        "button:has-text('存草稿')",
        "button:has-text('保存草稿')",
        "button:has-text('保存')",
        "text=存草稿",
        "text=保存草稿",
    )
    # 必须精确匹配「发布」，避免点到「定时发布 / 文章发布规范」
    publish_button_selectors = (
        ".post-footer__container-right button.ne-button-color-primary",
        ".post-footer button.ne-button-color-primary",
        ".post-footer button.ne-button-contained:has-text('发布')",
        "button.ne-button-color-primary:has-text('发布')",
    )

    def option_fields(self) -> list[CredentialField]:
        return [
            self.publish_mode_field(),
            CredentialField(
                key="cover_layout",
                label="封面",
                type="select",
                default="auto",
                required=True,
                options=[
                    {"label": "自动", "value": "auto"},
                    {"label": "单图", "value": "single"},
                    {"label": "三图", "value": "three"},
                    {"label": "大图", "value": "large"},
                ],
                help_text=(
                    "对应发文页「封面」：三图/单图/大图/自动。"
                    "「自动」需正文已通过工具栏插入图片；非自动时需上传封面图。"
                ),
            ),
            CredentialField(
                key="cover_image",
                label="封面图",
                type="image",
                help_text="单图/大图上传 1 张；三图暂用同一张图填充。选「自动」可不传。",
            ),
            CredentialField(
                key="content_declaration",
                label="声明",
                type="select",
                default="none",
                options=[
                    {"label": "不开启声明", "value": "none"},
                    {"label": "内容由AI生成", "value": "ai"},
                    {"label": "个人原创，仅供参考", "value": "original"},
                    {"label": "取材网络，谨慎辨别", "value": "network"},
                    {"label": "虚构演绎，仅供娱乐", "value": "fiction"},
                ],
                help_text="对应发文页「声明」开关与下拉选项。",
            ),
        ]

    def validate(self, ctx: PublishContext) -> list[str]:
        missing = super().validate(ctx)
        layout = str(ctx.option("cover_layout", "auto") or "auto").strip()
        if layout in {"single", "three", "large"} and not resolve_cover(ctx):
            missing.append("当前封面模式需要上传封面图")
        return missing

    def _resolve_wemedia_id(self, ctx_or_creds: Any = None) -> str:
        if hasattr(ctx_or_creds, "credentials"):
            ctx_or_creds = getattr(ctx_or_creds, "credentials", None)
        if isinstance(ctx_or_creds, dict):
            value = str(ctx_or_creds.get("wemedia_id") or "").strip()
            if value:
                return value
        return DEFAULT_WEMEDIA_ID

    def _home_url_for(self, wemedia_id: str | None = None) -> str:
        wid = (wemedia_id or DEFAULT_WEMEDIA_ID).strip() or DEFAULT_WEMEDIA_ID
        return f"{NEW_HOME_BASE}?wemediaId={wid}"

    def _editor_url_for(self, wemedia_id: str | None = None) -> str:
        wid = (wemedia_id or DEFAULT_WEMEDIA_ID).strip() or DEFAULT_WEMEDIA_ID
        return f"{EDITOR_BASE}?wemediaId={wid}"

    async def _discover_wemedia_id(self, page: Page) -> str:
        try:
            found = await page.evaluate(
                """() => {
                    const fromUrl = (location.href.match(/wemediaId=([^&#]+)/) || [])[1];
                    if (fromUrl) return decodeURIComponent(fromUrl);
                    try {
                        for (const key of Object.keys(localStorage || {})) {
                            const val = String(localStorage.getItem(key) || '');
                            const m = val.match(/W\\d{10,}/);
                            if (m) return m[0];
                        }
                    } catch (e) {}
                    return '';
                }"""
            )
            if found:
                return str(found).strip()
        except Exception:  # noqa: BLE001
            pass
        return DEFAULT_WEMEDIA_ID

    async def _on_mp_site(self, page: Page) -> bool:
        """已在 https://mp.163.com/ 且不是登录页 → 视为可落盘的后台会话页。"""
        url = (page.url or "").strip()
        lower = url.lower()
        if not lower.startswith("https://mp.163.com/"):
            return False
        if "login.html" in lower or "/login" in lower.split("?")[0]:
            return False
        return True

    async def _on_new_home(self, page: Page) -> bool:
        """兼容旧命名：等同于已在 https://mp.163.com/ 非登录后台页。"""
        return await self._on_mp_site(page)

    async def _settle_login_session(self, page: Page, *, seconds: float = 5) -> None:
        """已在 mp 后台时停留，让 Cookie/localStorage 写稳；不再 goto 其他地址。"""
        logger.info(f"[网易号] 停留当前页落盘登录态：{page.url}（约 {seconds:.0f}s）")
        await page.wait_for_timeout(int(seconds * 1000))

    async def _cookie_summary(self, context: BrowserContext) -> str:
        try:
            cookies = await context.cookies()
        except Exception:  # noqa: BLE001
            return "cookies=?"
        names = sorted({c.get("name", "") for c in cookies if c.get("name")})
        auth = [n for n in names if n in _AUTH_COOKIE_NAMES or n in _REG_MOBILE_COOKIE_NAMES]
        return f"total={len(cookies)} auth={auth or '-'}"

    async def _mp_session_ready(
        self, context: BrowserContext, page: Page, *, settle_s: float = 6
    ) -> bool:
        """真正可用的 mp 会话：停留后仍不在 login，且有强 Cookie 或后台 UI。

        仅 URL 短暂落到 subscribe_v4 不够——SPA 壳子会先显示首页再踢回登录，
        且无 Expires 的会话 Cookie 在关浏览器后也会丢。
        """
        if page.is_closed():
            return False
        if await self._on_mp_login_page(page):
            return False
        if not await self._on_mp_site(page):
            return False

        await self._settle_login_session(page, seconds=settle_s)
        if page.is_closed() or await self._on_mp_login_page(page):
            logger.warning(f"[网易号] 停留后被踢回登录页 url={page.url}")
            return False
        if not await self._on_mp_site(page):
            return False

        strong = await self._strong_session_cookie(context)
        ui_ok = await self._logged_in_ui_visible(page)
        summary = await self._cookie_summary(context)
        if strong or ui_ok:
            logger.info(
                f"[网易号] 会话就绪 strong={strong} ui={ui_ok} {summary} url={page.url}"
            )
            return True
        logger.warning(
            f"[网易号] 仅停在后台 URL，但无强会话 Cookie/后台菜单，视为未登录；{summary} url={page.url}"
        )
        return False

    async def _ensure_mp_home(self, page: Page, *, wemedia_id: str | None = None) -> None:
        """仅当仍在登录页时，跳一次新版首页；已在 mp.163.com 则不再跳转。"""
        if await self._on_mp_site(page):
            await self._settle_login_session(page, seconds=2)
            return
        wid = wemedia_id or await self._discover_wemedia_id(page)
        target = self._home_url_for(wid)
        try:
            logger.info(f"[网易号] 从登录页进入新版首页：{target}")
            await page.goto(target, wait_until="domcontentloaded", timeout=60_000)
            await self._settle_login_session(page, seconds=4)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[网易号] 打开新版首页失败：{exc}")

    async def detect_login(self, context: BrowserContext, page: Page) -> bool:
        if await self._on_mp_login_page(page):
            return False
        if not await self._on_mp_site(page):
            return False
        # 禁止「只看 URL」误判：必须有强 Cookie 或可见后台菜单
        if await self._strong_session_cookie(context):
            return True
        if await self._logged_in_ui_visible(page):
            return True
        return False

    async def _complete_mp_session(
        self,
        context: BrowserContext,
        page: Page,
        *,
        wemedia_id: str | None = None,
    ) -> bool:
        """验证码后只跳一次新版首页并严格校验会话；禁止连环跳旧地址。"""
        if await self._on_mp_site(page):
            return await self._mp_session_ready(context, page, settle_s=5)

        if not await self._on_mp_login_page(page) and not await self._reg_sms_done(
            context, page
        ):
            return False

        wid = wemedia_id or await self._discover_wemedia_id(page) or DEFAULT_WEMEDIA_ID
        target = self._home_url_for(wid)
        try:
            logger.info(f"[网易号] 登录后仅跳转一次新版首页：{target}")
            await page.goto(target, wait_until="domcontentloaded", timeout=60_000)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[网易号] 跳转新版首页失败：{exc}")
            return False

        if await self._on_mp_login_page(page):
            logger.warning("[网易号] 跳转新版首页后又回到登录页，会话未建立")
            return False

        return await self._mp_session_ready(context, page, settle_s=6)

    async def _urs_frame(self, page: Page, *, timeout_s: float = 20) -> Frame:
        """网易通行证登录框嵌在 dl.reg.163.com iframe 里。"""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            for frame in page.frames:
                if "dl.reg.163.com" in (frame.url or ""):
                    return frame
            await page.wait_for_timeout(400)
        raise RuntimeError("找不到网易登录框（iframe），请确认登录页未改版")

    async def _find_urs_frame(self, page: Page) -> Frame | None:
        for frame in page.frames:
            if "dl.reg.163.com" in (frame.url or ""):
                return frame
        return None

    async def _phone_input_visible(self, frame: Frame) -> bool:
        for selector in (
            "input[data-loginname='loginMobile']",
            "input[name='mobile']",
            "input[type='tel']",
            "input[data-type='phone']",
            "input[data-placeholder*='手机']",
            "input[placeholder*='手机']",
        ):
            try:
                if await frame.locator(selector).first.is_visible(timeout=800):
                    return True
            except Exception:  # noqa: BLE001
                continue
        return False

    async def prepare_login_page(self, page: Page) -> None:
        """默认是邮箱登录，切到手机号登录（只点切换 Tab，避免重复点击把面板切回去）。"""
        frame = await self._urs_frame(page)
        if await self._phone_input_visible(frame):
            return

        # 不要点 #mobileModule：它是面板容器，重复点击可能把「手机号」切回「邮箱」
        for selector in (
            "[data-action='goMbLogin']",
            "a[data-action='goMbLogin']",
            "#mobileModuleTab",
            ".tab-mobile",
            "text=手机号登录",
            "text=手机登录",
        ):
            try:
                tab = frame.locator(selector).first
                if await tab.is_visible(timeout=1_500):
                    await tab.click(timeout=5_000)
                    await page.wait_for_timeout(800)
                    if await self._phone_input_visible(frame):
                        return
            except Exception:  # noqa: BLE001
                continue

        if not await self._phone_input_visible(frame):
            logger.warning("[网易号] 未能自动切到手机号登录，请在弹窗中手动切换")

    async def fill_login_form(self, page: Page, username: str, password: str) -> None:
        """在 iframe 内填写手机号；验证码需用户手动完成。"""
        frame = await self._urs_frame(page)
        # login() 已调用过 prepare；这里仅在尚未出现手机号框时再切一次
        if not await self._phone_input_visible(frame):
            await self.prepare_login_page(page)
            frame = await self._urs_frame(page)

        phone_selectors = (
            "input[data-loginname='loginMobile']",
            "input[name='mobile']",
            "input[type='tel']",
            "input[data-type='phone']",
            "input[data-placeholder*='手机']",
            "input[placeholder*='手机']",
        )
        filled = False
        for selector in phone_selectors:
            try:
                box = frame.locator(selector).first
                if await box.is_visible(timeout=2_000):
                    await box.click(timeout=5_000)
                    await box.fill(username, timeout=10_000)
                    filled = True
                    break
            except Exception:  # noqa: BLE001
                continue

        if not filled:
            raise RuntimeError(
                "找不到手机号输入框（登录框在 iframe 内），请在弹出的浏览器里手动输入"
            )

    async def _has_auth_cookie(self, context: BrowserContext) -> bool:
        p_info = ""
        for name in _AUTH_COOKIE_NAMES:
            value = await self.cookie_value(context, name)
            if not value:
                continue
            if name == "P_INFO":
                p_info = value
                # 未登录时 P_INFO 可能很短或为空壳
                if len(value) < 24:
                    continue
                return True
            return True

        reg_hits = 0
        for name in _REG_MOBILE_COOKIE_NAMES:
            if await self.cookie_value(context, name):
                reg_hits += 1
        # 验证码已在 reg 域完成，但 mp 会话 cookie 名可能不是 NTES_YD_SESS
        if reg_hits >= 2 and p_info:
            return True
        return False

    async def _logged_in_ui_visible(self, page: Page) -> bool:
        for selector in _LOGGED_IN_UI:
            try:
                if await page.locator(selector).first.is_visible(timeout=1_500):
                    return True
            except Exception:  # noqa: BLE001
                continue
        return False

    async def _on_mp_login_page(self, page: Page) -> bool:
        return "mp.163.com" in (page.url or "") and "login.html" in (page.url or "")

    async def _strong_session_cookie(self, context: BrowserContext) -> bool:
        for name in ("NTES_YD_SESS", "NTES_SESS", "NTES_PASSPORT", "S_INFO", "THE_INFO"):
            if await self.cookie_value(context, name):
                return True
        return False

    async def _reg_sms_done(self, context: BrowserContext, page: Page) -> bool:
        """短信验证完成信号。不要用残留的 l_yd_sign 误判，否则会过早跳首页打断输入。"""
        if await self._strong_session_cookie(context):
            return True
        try:
            for frame in page.frames:
                if "dl.reg.163.com" not in (frame.url or ""):
                    continue
                # 手机号框还在 → 用户仍在输验证码
                if await self._phone_input_visible(frame):
                    return False
                text = ""
                try:
                    text = await frame.locator("body").inner_text(timeout=1_000)
                except Exception:  # noqa: BLE001
                    text = ""
                if any(k in text for k in ("登录成功", "正在跳转", "验证成功", "登录中")):
                    return True
        except Exception:  # noqa: BLE001
            pass
        return False

    async def on_login_wait_tick(
        self, context: BrowserContext, page: Page
    ) -> None:
        """用户还在输验证码时绝不 goto；验证码走完后只跳一次新版首页并严格校验。"""
        if page.is_closed():
            return
        # 已在后台 URL：做严格会话校验（可能仍失败并保持等待）
        if await self._on_mp_site(page):
            if getattr(self, "_session_settled", False):
                return
            if await self._mp_session_ready(context, page, settle_s=5):
                self._session_settled = True
                self._home_jump_done = True
            return
        if not await self._on_mp_login_page(page):
            return
        try:
            frame = await self._find_urs_frame(page)
            if frame is not None and await self._phone_input_visible(frame):
                return
        except Exception:  # noqa: BLE001
            pass
        if not await self._reg_sms_done(context, page):
            return
        if getattr(self, "_home_jump_done", False):
            return
        wid = getattr(self, "_login_wemedia_id", None)
        ok = await self._complete_mp_session(context, page, wemedia_id=wid)
        if ok:
            self._home_jump_done = True
            self._session_settled = True

    async def login(
        self, account_id: int, credentials: dict[str, Any], *, wait_seconds: int = 300
    ) -> LoginState:
        """网易号登录：短信成功后进入新版首页，严格校验 Cookie/UI 后再落盘。"""
        import asyncio
        import time as time_mod

        from app.services.browser import take_screenshot

        username = str(credentials.get("username") or "").strip()
        if not username:
            return LoginState(False, "请先填写手机号再点登录")

        wemedia_id = self._resolve_wemedia_id(credentials)
        self._login_wemedia_id = wemedia_id
        self._home_jump_done = False
        self._session_settled = False
        login_url = (
            "https://mp.163.com/login.html?url="
            + "https%3A%2F%2Fmp.163.com%2Fsubscribe_v4%2Findex.html%23%2Fhome"
            + f"%3FwemediaId%3D{wemedia_id}"
        )

        key = self.profile_key(account_id)
        try:
            async with self.session(account_id, headless=False) as (context, page):
                await page.goto(
                    login_url, wait_until="domcontentloaded", timeout=60_000
                )
                if await self._mp_session_ready(context, page, settle_s=4):
                    return LoginState(True, f"{self.name} 登录态有效（已在新版后台页）")

                try:
                    await self.prepare_login_page(page)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"[{key}] 打开登录入口失败: {exc}")

                try:
                    await self.fill_login_form(page, username, "")
                    filled = True
                except Exception as exc:  # noqa: BLE001
                    filled = False
                    logger.warning(f"[{key}] 自动填写登录表单失败: {exc}")

                logger.info(
                    f"[{key}] 等待登录完成，最长 {wait_seconds}s；"
                    "验证码通过后须稳定停在后台且出现菜单/强 Cookie，才会记为成功"
                )

                deadline = time_mod.monotonic() + wait_seconds
                while time_mod.monotonic() < deadline:
                    if page.is_closed():
                        break
                    try:
                        await self.on_login_wait_tick(context, page)
                    except Exception as exc:  # noqa: BLE001
                        if "closed" in str(exc).lower():
                            break
                        logger.warning(f"[{key}] 登录等待钩子异常: {exc}")

                    if page.is_closed():
                        break

                    if self._session_settled and await self.detect_login(context, page):
                        summary = await self._cookie_summary(context)
                        logger.info(
                            f"[{key}] 登录态已记录 {summary} url={page.url}"
                        )
                        # 再给 Chromium 一点时间把 Cookie 刷到 profile
                        await page.wait_for_timeout(2000)
                        return LoginState(
                            True,
                            f"{self.name} 登录成功（已校验后台会话，{summary}）",
                        )

                    await asyncio.sleep(2)

                if page.is_closed():
                    logger.info(f"[{key}] 浏览器已关闭，无头复检登录态")
                else:
                    if not self._home_jump_done and not await self._on_mp_site(page):
                        try:
                            ok = await self._complete_mp_session(
                                context, page, wemedia_id=wemedia_id
                            )
                            if ok:
                                self._home_jump_done = True
                                self._session_settled = True
                                summary = await self._cookie_summary(context)
                                return LoginState(
                                    True,
                                    f"{self.name} 登录成功（已校验新版首页会话，{summary}）",
                                )
                        except Exception:  # noqa: BLE001
                            pass
                    shot = await take_screenshot(page, key, "login_timeout")
                    return LoginState(
                        False,
                        "等待超时：未形成可复用的网易号后台会话（需强 Cookie 或后台菜单）。"
                        "请勾选「十天内免登录」（如有），验证码通过后等到菜单出现再关窗。"
                        f"目标页：{self._home_url_for(wemedia_id)}",
                        shot,
                    )
        except Exception as exc:  # noqa: BLE001
            if "closed" not in str(exc).lower():
                logger.exception(f"[{key}] 打开登录页失败: {exc}")
                return LoginState(False, f"打开登录页失败：{exc}")

        try:
            await asyncio.sleep(1)
            state = await self.check_login(account_id, credentials)
            if state.logged_in:
                return LoginState(
                    True, f"{self.name} 登录成功（关闭浏览器后已确认会话落盘）"
                )
            return LoginState(
                False,
                "浏览器已关闭，但未检测到可复用的后台会话（Cookie/菜单不足）。"
                "短信通过后请等到后台菜单出现；有「十天内免登录」请勾选后再关窗。"
                f"目标：{self._home_url_for(wemedia_id)}",
            )
        except Exception as exc:  # noqa: BLE001
            return LoginState(False, f"登录复检失败：{exc}")

    async def prepare_publish_session(
        self, context: BrowserContext, page: Page
    ) -> None:
        wid = await self._discover_wemedia_id(page)
        await self._ensure_mp_home(page, wemedia_id=wid)

    async def _editor_ready(self, page: Page) -> bool:
        if await self._on_mp_login_page(page):
            return False
        url = (page.url or "").lower()
        if "layout/404" in url or "#/layout/404" in url:
            return False
        if "article-publish" not in url and "404" in url:
            return False
        for selector in self.title_selectors + self.body_selectors[:2]:
            try:
                if await page.locator(selector).first.is_visible(timeout=2_000):
                    return True
            except Exception:  # noqa: BLE001
                continue
        return False

    async def _open_editor_via_home_click(
        self, page: Page, *, wemedia_id: str | None = None
    ) -> str:
        """首页「开始创作 → 图文」入口（SPA 内跳到 #/article-publish）。"""
        await self._ensure_mp_home(page, wemedia_id=wemedia_id)
        await page.wait_for_timeout(1500)
        for selector in (
            ".content__container__publish-item >> nth=0",
            ".content__container__publish-item:has-text('图文')",
            "text=图文",
        ):
            try:
                loc = page.locator(selector).first
                if not await loc.is_visible(timeout=2_000):
                    continue
                await loc.click(timeout=5_000)
                await page.wait_for_timeout(3500)
                if await self._editor_ready(page):
                    return page.url
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[网易号] 点击首页发文入口失败({selector}): {exc}")
        return page.url or ""

    async def _open_editor(
        self, page: Page, *, wemedia_id: str | None = None
    ) -> str:
        wid = (
            (wemedia_id or "").strip()
            or await self._discover_wemedia_id(page)
            or DEFAULT_WEMEDIA_ID
        )
        candidates = [
            self._editor_url_for(wid),
            EDITOR_BASE,
            *EDITOR_URLS,
        ]
        urls: list[str] = []
        for u in candidates:
            if u not in urls:
                urls.append(u)
        last_url = page.url or ""
        for editor_url in urls:
            try:
                logger.info(f"[网易号] 打开发文页：{editor_url}")
                await page.goto(
                    editor_url, wait_until="domcontentloaded", timeout=60_000
                )
                await page.wait_for_timeout(3500)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[网易号] 打开发文页失败：{exc}")
                continue
            last_url = page.url or ""
            if await self._editor_ready(page):
                return last_url

        # URL 直达失败时，走首页「图文」按钮
        logger.warning("[网易号] 直达发文页失败，尝试首页「图文」入口")
        clicked = await self._open_editor_via_home_click(page, wemedia_id=wid)
        if await self._editor_ready(page):
            return clicked or page.url
        return last_url or clicked or page.url

    async def publish_via_dom(
        self, ctx, context, page  # type: ignore[override]
    ) -> PublishResult:
        result = PublishResult(success=False)
        wid = self._resolve_wemedia_id(getattr(ctx, "credentials", None) or {})
        if not wid or wid == DEFAULT_WEMEDIA_ID:
            discovered = await self._discover_wemedia_id(page)
            if discovered:
                wid = discovered
        editor_url = await self._open_editor(page, wemedia_id=wid)
        if await self._on_mp_login_page(page):
            raise PlatformApiError(
                "未进入网易号发文页（被重定向到登录页）。"
                "请重新登录，并在验证码通过后等待跳转到网易号首页（地址栏不含 login.html）"
            )
        if "layout/404" in (page.url or "") or not await self._editor_ready(page):
            raise PlatformApiError(
                f"未进入网易号发文页（当前 {page.url}）。"
                "请确认登录有效；发文入口应为 #/article-publish"
            )

        title = str(ctx.payload.get("title") or ctx.title or "未命名文章")
        if len(title) < 5:
            title = (title + "……文章").strip()
        title = title[: self.max_title_length]
        content = str(ctx.payload.get("content") or ctx.content or "")

        if not await fill_first_visible(page, self.title_selectors, title):
            raise PlatformApiError(
                f"找不到标题输入框（当前 {page.url}），页面可能已改版或未登录"
            )
        result.log(f"已填写标题：{title[:40]}")

        await self._dismiss_blocking_modals(page)
        # 按原文 <img> 位置分段写入：文字粘贴 + 工具栏插图交错，避免图片全部堆到文末
        body_html = self._prepare_body_html(content, title=title, keep_images=True)
        inserted = await self._write_body_with_inline_images(
            context, page, body_html, result
        )
        if not await self._footer_ready(page):
            raise PlatformApiError(
                "写入正文后发文页底部操作栏消失（编辑器可能被异常 HTML 打崩），请重试"
            )
        img_total = len(_IMG_SRC_RE.findall(body_html))
        logger.info(f"[网易号] 正文写入完成，插图 {inserted}/{img_total}")
        result.log(f"正文写入完成，插图 {inserted}/{img_total}")
        if img_total > 0 and inserted <= 0:
            raise PlatformApiError(
                "正文图片未能插入网易编辑器（平台要求正文至少上传一张图才能发图文）"
            )
        if img_total <= 0:
            result.log("正文无图片，将以纯文发布（封面自动可能失败）", level="warning")
        await page.wait_for_timeout(800)

        await self._apply_publish_options(ctx, context, page, result)
        await self._dismiss_blocking_modals(page)

        # 底部操作栏可能需滚入视口；新版没有「存草稿」文案，主要靠「发布」
        try:
            await page.locator(".post-footer").first.scroll_into_view_if_needed(
                timeout=3_000
            )
        except Exception:  # noqa: BLE001
            await page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(500)

        draft = ctx.as_draft()
        clicked = False
        if draft:
            clicked = await self._click_exact_footer_button(page, prefer_draft=True)
            if not clicked:
                clicked = await click_first_visible(page, self.draft_button_selectors)
            if clicked:
                await page.wait_for_timeout(2000)
                result.success = True
                result.url = page.url
                result.message = "网易号已存草稿（页面操作）"
                result.detail = {"mode": "dom", "draft": True, "editor": editor_url}
                result.log(f"mode=draft url={page.url}")
                return result
            # 新版发文页只有「预览 / 定时发布 / 发布」，没有存草稿；自动保存不算任务成功
            raise PlatformApiError(
                "网易号新版发文页没有「存草稿」按钮（内容会自动保存到编辑态）。"
                "请在发布配置里把「发布模式」改为「正式发布」后再发。"
            )

        publish_api: dict[str, Any] = {}

        async def _capture_publish_resp(resp) -> None:
            try:
                if "publishV2" not in (resp.url or ""):
                    return
                text = await resp.text()
                publish_api["status"] = resp.status
                publish_api["body"] = text[:500]
                try:
                    data = json.loads(text) if text else {}
                except json.JSONDecodeError:
                    data = {}
                publish_api["parsed"] = data
                logger.info(
                    f"[网易号] publishV2 status={resp.status} "
                    f"body={(text or '')[:180]}"
                )
            except Exception:  # noqa: BLE001
                pass

        # 必须在点击前挂上监听，否则会漏掉瞬间返回的 publishV2
        page.on("response", _capture_publish_resp)

        try:
            async with page.expect_response(
                lambda r: "publishV2" in r.url and r.request.method == "POST",
                timeout=20_000,
            ) as pub_wait:
                clicked = await self._click_exact_footer_button(
                    page, prefer_draft=False
                )
                if not clicked:
                    clicked = await click_first_visible(
                        page, self.publish_button_selectors
                    )
                if not clicked:
                    raise PlatformApiError(
                        "找不到发布按钮（新版发文页底部应为「预览 / 定时发布 / 发布」）"
                    )
                await page.wait_for_timeout(800)
                for sel in (
                    "button:has-text('确定')",
                    "button:has-text('确认')",
                    "button:has-text('确认发布')",
                    ".ne-modal button:has-text('确定')",
                    ".ne-modal button.ne-button-color-primary",
                ):
                    try:
                        loc = page.locator(sel).first
                        if await loc.is_visible(timeout=800):
                            # 避开错误提示弹窗的「确认」
                            modal_text = ""
                            try:
                                modal_text = (
                                    await page.locator(".ne-modal")
                                    .first.inner_text(timeout=400)
                                ) or ""
                            except Exception:  # noqa: BLE001
                                pass
                            if any(
                                k in modal_text
                                for k in ("失败", "至少上传", "请上传", "请选择")
                            ):
                                continue
                            await loc.click(timeout=3_000)
                            await page.wait_for_timeout(800)
                            break
                    except Exception:  # noqa: BLE001
                        continue
            try:
                resp = await pub_wait.value
                text = await resp.text()
                publish_api["status"] = resp.status
                publish_api["body"] = text[:500]
                try:
                    publish_api["parsed"] = json.loads(text) if text else {}
                except json.JSONDecodeError:
                    publish_api["parsed"] = {}
                logger.info(
                    f"[网易号] expect publishV2 status={resp.status} "
                    f"body={(text or '')[:180]}"
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[网易号] 读取 publishV2 响应失败：{exc}")
        except PlatformApiError:
            raise
        except Exception as exc:  # noqa: BLE001
            # 超时未收到 publishV2：可能被前端校验拦住
            logger.warning(f"[网易号] 点击发布后未捕获到 publishV2：{exc}")
            if not await self._click_exact_footer_button(page, prefer_draft=False):
                if not await click_first_visible(page, self.publish_button_selectors):
                    raise PlatformApiError(
                        "找不到发布按钮（新版发文页底部应为「预览 / 定时发布 / 发布」）"
                    ) from exc

        if await self._schedule_dialog_visible(page):
            await self._dismiss_schedule_dialog(page)
            if not await self._click_exact_footer_button(page, prefer_draft=False):
                raise PlatformApiError("点击发布后出现定时发布弹层，未能完成发布")
            await page.wait_for_timeout(1500)

        final_url = await self._wait_publish_success(
            page, result, publish_api=publish_api
        )
        result.success = True
        result.url = final_url
        result.message = "网易号已发布（页面操作）"
        result.detail = {
            "mode": "dom",
            "draft": False,
            "editor": editor_url,
            "publish_api": publish_api or None,
        }
        result.log(f"mode=publish url={final_url}")
        logger.info(f"[网易号] DOM 投递完成 draft=False url={final_url}")
        return result

    async def _dismiss_blocking_modals(self, page: Page) -> None:
        """关掉误触「文档导入」等遮挡编辑区的弹层（不要关插图/封面选择器）。"""
        for _ in range(3):
            closed = False
            try:
                modal = page.locator(".ne-modal").first
                if not await modal.is_visible(timeout=400):
                    return
                text = ((await modal.inner_text(timeout=500)) or "").strip()
                cls = (await modal.get_attribute("class")) or ""
                # 插图/封面素材弹层交给专门流程处理
                if any(
                    k in cls or k in text
                    for k in ("picture-adder", "cover-picture", "本地上传", "素材库")
                ):
                    if "文档导入只支持" not in text and "正文中至少上传" not in text:
                        return
                # 明确的提示/错误弹窗
                if any(
                    k in text
                    for k in ("文档导入只支持", "正文中至少上传", "提示")
                ):
                    btn = modal.locator(
                        "button:has-text('确认'), button:has-text('确定')"
                    ).first
                    if await btn.is_visible(timeout=500):
                        await btn.click(timeout=2_000)
                        await page.wait_for_timeout(400)
                        closed = True
            except Exception:  # noqa: BLE001
                return
            if not closed:
                break

    def _strip_img_tags(self, html: str) -> str:
        return re.sub(r"<img\b[^>]*/?>", "", html or "", flags=re.I)

    def _split_html_by_images(self, html: str) -> list[tuple[str, str | None]]:
        """按 <img> 切段，返回 [(文字HTML, 其后图片src|None), ...]。"""
        text = html or ""
        parts: list[tuple[str, str | None]] = []
        last = 0
        for match in _IMG_TAG_RE.finditer(text):
            parts.append((text[last : match.start()], match.group(1)))
            last = match.end()
        parts.append((text[last:], None))
        return parts

    async def _resolve_image_file(
        self, context: BrowserContext, src: str
    ) -> Path | None:
        """把正文图片 src 解析成可供工具栏上传的本地文件。"""
        from app.core.config import BACKEND_DIR
        import hashlib

        value = (src or "").strip()
        if not value:
            return None
        local = local_upload_path(value)
        if local is None and value.startswith(("http://", "https://")):
            parsed = urlparse(value)
            if parsed.path.startswith("/uploads/"):
                local = local_upload_path(parsed.path)
        if local is not None and local.is_file():
            return local

        data: bytes | None = None
        filename = "image.jpg"
        if value.startswith("data:image/"):
            loaded = await self._load_image_bytes(context, value)
            if loaded:
                data, filename, _ = loaded
        elif value.startswith(("http://", "https://", "//")):
            url = _normalize_netease_img_url(value)
            try:
                resp = await context.request.get(url, timeout=60_000)
                if resp.ok:
                    data = await resp.body()
                    filename = Path(urlparse(url).path).name or "remote.jpg"
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[网易号] 正文图下载失败 {url[:100]}：{exc}")
        else:
            loaded = await self._load_image_bytes(context, value)
            if loaded:
                data, filename, _ = loaded
        if not data:
            logger.warning(f"[网易号] 正文图无法读取，跳过：{value[:100]}")
            return None
        ext = Path(filename).suffix or f".{_sniff_image(data)[0]}"
        if len(ext) > 5 or "?" in ext:
            ext = f".{_sniff_image(data)[0]}"
        tmp = (
            BACKEND_DIR
            / "data"
            / "uploads"
            / f"_netease_body_{hashlib.md5(data).hexdigest()[:12]}{ext}"
        )
        tmp.parent.mkdir(parents=True, exist_ok=True)
        if not tmp.is_file():
            tmp.write_bytes(data)
        return tmp

    async def _write_body_with_inline_images(
        self,
        context: BrowserContext,
        page: Page,
        html: str,
        result: PublishResult,
        *,
        max_images: int = 8,
    ) -> int:
        """按原文顺序：粘贴文字段 → 工具栏插图，保持图片夹在段落中间。"""
        parts = self._split_html_by_images(html)
        img_count = sum(1 for _, src in parts if src)
        logger.info(f"[网易号] 按位插图：文字段 {len(parts)}，图片 {img_count}")
        result.log(f"按位插图：文字段 {len(parts)}，图片 {img_count}")

        # 先清空编辑器
        if not await self._paste_netease_html(page, "<p></p>", clear=True):
            # 空内容粘贴也可能返回 False，再手动清空一次
            try:
                editor = page.locator(".public-DraftEditor-content").first
                await editor.click(timeout=5_000)
                await page.keyboard.press("Control+A")
                await page.keyboard.press("Backspace")
            except Exception:  # noqa: BLE001
                pass

        inserted = 0
        first_text = True
        for chunk, img_src in parts:
            chunk_html = (chunk or "").strip()
            # 去掉段内残留空 img
            chunk_html = self._strip_img_tags(chunk_html).strip()
            if chunk_html:
                ok = await self._paste_netease_html(
                    page, chunk_html, clear=first_text
                )
                first_text = False
                if not ok:
                    raise PlatformApiError(
                        "写入正文失败：网易编辑器不接受 insertHTML，剪贴板粘贴也未成功"
                    )
                await page.wait_for_timeout(400)

            if not img_src:
                continue
            if inserted >= max_images:
                result.log(
                    f"正文图超过 {max_images} 张，后续图片已跳过",
                    level="warning",
                )
                continue
            path = await self._resolve_image_file(context, img_src)
            if path is None:
                continue
            # 插到当前光标后（即刚贴完的文字段之后）
            if await self._insert_one_body_image_via_toolbar(page, path, result):
                inserted += 1
                first_text = False
            await page.wait_for_timeout(300)

        # 全文都无文字、只有图时，至少保证编辑器非空结构
        if first_text and inserted <= 0:
            if not await self._paste_netease_html(page, "<p></p>", clear=True):
                raise PlatformApiError("写入正文失败：编辑器无法初始化")
        return inserted

    async def _insert_one_body_image_via_toolbar(
        self, page: Page, path: Path, result: PublishResult
    ) -> bool:
        """在当前光标位置通过工具栏插入一张正文图。"""
        if not path.is_file():
            return False
        try:
            await self._dismiss_blocking_modals(page)
            editor = page.locator(".public-DraftEditor-content").first
            await editor.click(timeout=5_000)
            await page.wait_for_timeout(150)
            # 按位写入时正文是顺序追加的：插图前先落到当前文末（即刚贴完的段落后）
            try:
                await page.keyboard.press("Control+End")
            except Exception:  # noqa: BLE001
                pass
            icon = page.locator('img.twoStatusIcon[src*="icon_image"]').first
            await icon.click(timeout=5_000)
            modal = page.locator(".ne-modal.picture-adder").first
            try:
                await modal.wait_for(state="visible", timeout=8_000)
            except Exception:  # noqa: BLE001
                modal = page.locator(".ne-modal").filter(
                    has_text=re.compile(r"本地上传")
                ).first
                await modal.wait_for(state="visible", timeout=5_000)
            try:
                tab = modal.locator(".ne-tab").filter(
                    has_text=re.compile(r"本地上传")
                ).first
                if await tab.is_visible(timeout=800):
                    await tab.click(timeout=2_000)
            except Exception:  # noqa: BLE001
                pass
            file_input = modal.locator(
                "input[type=file][accept*='image'], input[type=file]"
            ).first
            async with page.expect_response(
                lambda r: "picupload" in r.url and r.request.method == "POST",
                timeout=60_000,
            ) as resp_info:
                await file_input.set_input_files(str(path), timeout=15_000)
            try:
                resp = await resp_info.value
                body_text = await resp.text()
                if resp.status >= 400:
                    raise PlatformApiError(f"正文图上传 HTTP {resp.status}")
                try:
                    body_json = json.loads(body_text) if body_text else {}
                except json.JSONDecodeError:
                    body_json = {}
                if isinstance(body_json, dict):
                    data_obj = body_json.get("data")
                    has_url = isinstance(data_obj, dict) and bool(data_obj.get("url"))
                    if body_json.get("code") not in (200, "200") and not has_url:
                        raise PlatformApiError(
                            f"正文图上传失败：{body_json.get('msg') or body_text[:120]}"
                        )
            except PlatformApiError:
                raise
            except Exception:  # noqa: BLE001
                pass
            try:
                await modal.locator(
                    ".picture-container img, .area-uploader img, "
                    "img[src*='dingyue'], img[src*='126.net']"
                ).first.wait_for(state="visible", timeout=20_000)
            except Exception:  # noqa: BLE001
                await page.wait_for_timeout(3000)
            confirm = page.locator(
                ".ne-modal.picture-adder .ne-modal-footer button.ne-button-color-primary, "
                ".ne-modal .ne-modal-footer button.ne-button-color-primary"
            ).first
            clicked_confirm = False
            for _ in range(30):
                try:
                    if not await confirm.is_visible(timeout=300):
                        await page.wait_for_timeout(400)
                        continue
                    disabled = await confirm.get_attribute("disabled")
                    aria = await confirm.get_attribute("aria-disabled")
                    cls = (await confirm.get_attribute("class")) or ""
                    if disabled or aria == "true" or "is-disabled" in cls:
                        await page.wait_for_timeout(400)
                        continue
                    await confirm.click(timeout=5_000)
                    clicked_confirm = True
                    break
                except Exception:  # noqa: BLE001
                    await page.wait_for_timeout(400)
            if not clicked_confirm:
                await confirm.click(timeout=8_000, force=True)
            try:
                await page.locator(".ne-modal.picture-adder").wait_for(
                    state="hidden", timeout=15_000
                )
            except Exception:  # noqa: BLE001
                await page.wait_for_timeout(1500)
            await page.wait_for_timeout(600)
            result.log(f"已插入正文图：{path.name}")
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[网易号] 工具栏插图失败 {path.name}：{exc}")
            result.log(f"插图失败 {path.name}：{exc}", level="warning")
            try:
                cancel = page.locator(
                    ".ne-modal.picture-adder button:has-text('取消')"
                ).first
                if await cancel.is_visible(timeout=800):
                    await cancel.click(timeout=2_000)
            except Exception:  # noqa: BLE001
                pass
            return False

    async def _load_image_bytes(
        self, context: BrowserContext, src: str
    ) -> tuple[bytes, str, str] | None:
        value = (src or "").strip()
        if not value:
            return None
        if value.startswith("data:image/"):
            try:
                header, encoded = value.split(",", 1)
                mime = header.split(";")[0].split(":", 1)[1] or "image/jpeg"
                data = base64.b64decode(encoded)
                ext, mime = _sniff_image(data)
                return data, f"image.{ext}", mime
            except Exception:  # noqa: BLE001
                return None

        if value.startswith(("http://", "https://")):
            parsed = urlparse(value)
            if parsed.path.startswith("/uploads/"):
                value = parsed.path

        local = local_upload_path(value)
        if local is not None:
            data = local.read_bytes()
            mime = mimetypes.guess_type(local.name)[0] or _sniff_image(data)[1]
            return data, local.name, mime

        if value.startswith(("http://", "https://")):
            if _is_netease_cdn(value):
                return None
            try:
                resp = await context.request.get(value, timeout=60_000)
                if not resp.ok:
                    return None
                data = await resp.body()
                mime = resp.headers.get("content-type", "").split(";")[0].strip()
                if not mime.startswith("image/"):
                    ext, mime = _sniff_image(data)
                else:
                    ext = mime.split("/")[-1].split("+")[0] or "jpg"
                return data, f"remote.{ext}", mime
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[网易号] 下载图片失败 {value[:80]}：{exc}")
                return None

        name = value.rsplit("/", 1)[-1]
        local2 = local_upload_path(f"/uploads/{name}")
        if local2 is not None:
            data = local2.read_bytes()
            mime = mimetypes.guess_type(local2.name)[0] or _sniff_image(data)[1]
            return data, local2.name, mime
        return None

    async def _upload_image_bytes(
        self,
        context: BrowserContext,
        data: bytes,
        filename: str,
        mime: str,
        *,
        wemedia_id: str,
        page: Page | None = None,
    ) -> str:
        ext, sniffed = _sniff_image(data)
        mime = sniffed or mime or "image/jpeg"
        name = filename if "." in filename else f"image.{ext}"
        url = f"{PICUPLOAD_API}?wemediaId={wemedia_id or DEFAULT_WEMEDIA_ID}"
        resp = await context.request.post(
            url,
            multipart={
                "file": {
                    "name": name,
                    "mimeType": mime,
                    "buffer": data,
                },
                "from": PICUPLOAD_FROM,
            },
            headers={
                "referer": self._editor_url_for(wemedia_id),
                "origin": "https://mp.163.com",
            },
            timeout=60_000,
        )
        text = await resp.text()
        if resp.status == 403 and page is not None:
            # 偶发 WAF：退回页面内 fetch（同源 Cookie）
            b64 = base64.b64encode(data).decode()
            via_page = await page.evaluate(
                """async ({ b64, name, mime, wid, frm }) => {
                  const bin = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
                  const blob = new Blob([bin], { type: mime });
                  const fd = new FormData();
                  fd.append('file', blob, name);
                  fd.append('from', frm);
                  const resp = await fetch('/api/v3/upload/picupload?wemediaId=' + wid, {
                    method: 'POST', body: fd, credentials: 'include',
                  });
                  return { status: resp.status, body: await resp.text() };
                }""",
                {
                    "b64": b64,
                    "name": name,
                    "mime": mime,
                    "wid": wemedia_id or DEFAULT_WEMEDIA_ID,
                    "frm": PICUPLOAD_FROM,
                },
            )
            text = str((via_page or {}).get("body") or "")
            if int((via_page or {}).get("status") or 0) not in {200, 201}:
                raise PlatformApiError(
                    f"网易图床上传失败 HTTP {(via_page or {}).get('status')}：{text[:200]}"
                )
        elif not resp.ok:
            raise PlatformApiError(f"网易图床上传失败 HTTP {resp.status}：{text[:200]}")

        try:
            body = json.loads(text) if text else {}
        except json.JSONDecodeError as exc:
            raise PlatformApiError(f"网易图床响应不是 JSON：{text[:200]}") from exc
        data_obj = body.get("data") if isinstance(body, dict) else None
        raw_url = ""
        if isinstance(data_obj, dict):
            raw_url = str(data_obj.get("url") or "")
        if not raw_url and isinstance(body, dict):
            raw_url = str(body.get("url") or "")
        if body.get("code") not in (200, "200", None) and not raw_url:
            raise PlatformApiError(f"网易图床上传失败：{text[:200]}")
        if not raw_url:
            raise PlatformApiError(f"网易图床未返回 URL：{text[:200]}")
        return _normalize_netease_img_url(raw_url)

    async def _ensure_netease_image_url(
        self,
        context: BrowserContext,
        src: str,
        *,
        wemedia_id: str,
        cache: dict[str, str],
        page: Page | None = None,
    ) -> str | None:
        value = (src or "").strip()
        if not value:
            return None
        if value in cache:
            return cache[value]
        if value.startswith(("http://", "https://", "//")) and _is_netease_cdn(
            _normalize_netease_img_url(value)
        ):
            url = _normalize_netease_img_url(value)
            cache[value] = url
            return url
        loaded = await self._load_image_bytes(context, value)
        if loaded is None:
            return None
        data, filename, mime = loaded
        url = await self._upload_image_bytes(
            context, data, filename, mime, wemedia_id=wemedia_id, page=page
        )
        cache[value] = url
        logger.info(f"[网易号] 图片已上传图床：{value[:60]} -> {url}")
        return url

    async def _rewrite_content_images(
        self,
        context: BrowserContext,
        html: str,
        result: PublishResult,
        *,
        wemedia_id: str,
        page: Page | None = None,
    ) -> str:
        rewritten = html or ""
        srcs = _IMG_SRC_RE.findall(rewritten)
        if not srcs:
            return rewritten
        cache: dict[str, str] = {}
        ok = fail = 0
        for src in dict.fromkeys(srcs):
            try:
                cdn = await self._ensure_netease_image_url(
                    context,
                    src,
                    wemedia_id=wemedia_id,
                    cache=cache,
                    page=page,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[网易号] 正文图上传失败 {src[:80]}：{exc}")
                cdn = None
            if not cdn:
                fail += 1
                rewritten = re.sub(
                    rf'<img\b[^>]*?\bsrc=["\']{re.escape(src)}["\'][^>]*/?>',
                    "",
                    rewritten,
                    count=1,
                    flags=re.IGNORECASE,
                )
                continue
            ok += 1
            rewritten = rewritten.replace(f'src="{src}"', f'src="{cdn}"')
            rewritten = rewritten.replace(f"src='{src}'", f"src='{cdn}'")
        result.log(f"正文图片处理：成功 {ok}，失败/跳过 {fail}")
        return rewritten

    async def _apply_publish_options(
        self,
        ctx: PublishContext,
        context: BrowserContext,
        page: Page,
        result: PublishResult,
    ) -> None:
        layout = str(ctx.option("cover_layout", "auto") or "auto").strip()
        layout_label = _COVER_LAYOUT_LABEL.get(layout, "自动")
        try:
            radio = page.locator("label.cover-pic__radio").filter(
                has_text=re.compile(rf"^{re.escape(layout_label)}$")
            ).first
            if await radio.is_visible(timeout=2_000):
                await radio.click(timeout=5_000)
                await page.wait_for_timeout(600)
                result.log(f"封面：{layout_label}")
        except Exception as exc:  # noqa: BLE001
            result.log(f"设置封面类型失败：{exc}", level="warning")

        if layout in {"single", "three", "large"}:
            await self._upload_cover_images(ctx, context, page, result, layout=layout)

        decl = str(ctx.option("content_declaration", "none") or "none").strip()
        if decl and decl != "none":
            await self._set_declaration(page, decl, result)
        else:
            # 确保关闭声明开关，避免遗留上次状态
            await self._set_declaration_enabled(page, enabled=False, result=result)

    async def _set_declaration_enabled(
        self, page: Page, *, enabled: bool, result: PublishResult
    ) -> None:
        try:
            row = page.locator(".ne-easy-form-field").filter(has_text="声明").first
            sw = row.locator(
                "[role=switch], .ne-switch, .ne-switch-base:not(.ne-radio), input[type=checkbox]"
            ).first
            if not await sw.count():
                # 行内第一个非封面 radio 的开关
                sw = row.locator(".ne-switch, [class*=switch]").first
            if not await sw.count():
                return
            checked = False
            try:
                aria = await sw.get_attribute("aria-checked")
                cls = (await sw.get_attribute("class")) or ""
                checked = aria == "true" or "checked" in cls or "is-checked" in cls
            except Exception:  # noqa: BLE001
                checked = False
            if checked != enabled:
                await sw.click(timeout=5_000)
                await page.wait_for_timeout(500)
                result.log(f"声明开关：{'开' if enabled else '关'}")
        except Exception as exc:  # noqa: BLE001
            result.log(f"切换声明开关失败：{exc}", level="warning")

    async def _set_declaration(
        self, page: Page, decl_key: str, result: PublishResult
    ) -> None:
        label = _DECLARATION_LABEL.get(decl_key, "")
        if not label:
            return
        await self._set_declaration_enabled(page, enabled=True, result=result)
        try:
            row = page.locator(".ne-easy-form-field").filter(has_text="声明").first
            trigger = row.locator(
                "text=选择声明内容, .ne-select, [class*=select], input, .ne-easy-form-field-content-container"
            ).first
            # 更稳：点包含「选择声明」或已选声明文案的区域
            for sel in (
                "text=选择声明内容",
                f"text={label}",
                ".ne-select",
                "[class*=Select]",
            ):
                loc = row.locator(sel).first
                try:
                    if await loc.is_visible(timeout=800):
                        await loc.click(timeout=3_000)
                        break
                except Exception:  # noqa: BLE001
                    continue
            else:
                await row.locator(".ne-easy-form-field-content-container").first.click(
                    timeout=3_000
                )
            await page.wait_for_timeout(600)
            opt = page.locator(
                "[role=option], .ne-select-item, .ne-dropdown-item, li, div"
            ).filter(has_text=re.compile(rf"^{re.escape(label)}$")).first
            await opt.click(timeout=5_000)
            await page.wait_for_timeout(400)
            result.log(f"声明：{label}")
        except Exception as exc:  # noqa: BLE001
            result.log(f"设置声明失败：{exc}", level="warning")

    async def _upload_cover_images(
        self,
        ctx: PublishContext,
        context: BrowserContext,
        page: Page,
        result: PublishResult,
        *,
        layout: str,
    ) -> None:
        cover = resolve_cover(ctx)
        if not cover:
            raise PlatformApiError("当前封面模式需要封面图，请上传后再发")
        local = local_upload_path(cover)
        if local is None:
            # 尝试把远程图下到临时文件
            try:
                resp = await context.request.get(cover, timeout=30_000)
                if resp.ok:
                    from app.core.config import BACKEND_DIR
                    import hashlib

                    data = await resp.body()
                    suffix = Path(cover).suffix or ".jpg"
                    if "?" in suffix:
                        suffix = ".jpg"
                    tmp = (
                        BACKEND_DIR
                        / "data"
                        / "uploads"
                        / f"_netease_cover_{hashlib.md5(data).hexdigest()[:10]}{suffix}"
                    )
                    tmp.parent.mkdir(parents=True, exist_ok=True)
                    tmp.write_bytes(data)
                    local = tmp
            except Exception as exc:  # noqa: BLE001
                raise PlatformApiError(f"封面图不可读：{exc}") from exc
        if local is None or not local.is_file():
            raise PlatformApiError(f"封面图不可读：{cover[:120]}")

        times = 3 if layout == "three" else 1
        for i in range(times):
            try:
                await self._dismiss_blocking_modals(page)
                btn_candidates = (
                    ".cover-pic__single__content-btn",
                    ".cover-pic__content-btn",
                    ".cover-pic__large__content-btn",
                    ".cover-pic__body [class*='content-btn']",
                    ".cover-pic__body >> text=上传图片",
                )
                opened = False
                last_err: Exception | None = None
                for sel in btn_candidates:
                    try:
                        loc = page.locator(sel).nth(min(i, 2))
                        if not await loc.is_visible(timeout=800):
                            continue
                        await loc.click(timeout=5_000)
                        opened = True
                        break
                    except Exception as exc:  # noqa: BLE001
                        last_err = exc
                        continue
                if not opened:
                    raise PlatformApiError(
                        f"未找到封面上传入口（layout={layout}）：{last_err}"
                    )

                # 可能先提示「正文中至少上传一张图片」
                await page.wait_for_timeout(800)
                try:
                    tip = page.locator(".ne-modal").filter(
                        has_text=re.compile(r"正文中至少上传一张图片")
                    ).first
                    if await tip.is_visible(timeout=600):
                        await tip.locator("button:has-text('确认')").click(timeout=2_000)
                        raise PlatformApiError(
                            "封面上传要求正文先有图片；请确认正文插图已成功"
                        )
                except PlatformApiError:
                    raise
                except Exception:  # noqa: BLE001
                    pass

                modal = page.locator(
                    ".ne-modal.cover-picture, .ne-modal.picture-adder, .ne-modal"
                ).first
                await modal.wait_for(state="visible", timeout=8_000)
                # 优先本地上传 tab
                try:
                    tab = modal.locator(".ne-tab").filter(
                        has_text=re.compile(r"本地上传")
                    ).first
                    if await tab.is_visible(timeout=800):
                        await tab.click(timeout=2_000)
                except Exception:  # noqa: BLE001
                    pass
                file_input = modal.locator(
                    "input[type=file][accept*='image'], input[type=file]"
                ).first
                if await file_input.count():
                    try:
                        async with page.expect_response(
                            lambda r: "picupload" in r.url
                            and r.request.method == "POST",
                            timeout=60_000,
                        ):
                            await file_input.set_input_files(
                                str(local), timeout=15_000
                            )
                    except Exception:  # noqa: BLE001
                        await file_input.set_input_files(str(local), timeout=15_000)
                else:
                    async with page.expect_file_chooser(timeout=8_000) as fc_info:
                        await modal.get_by_text("本地上传", exact=False).first.click(
                            timeout=5_000
                        )
                    await (await fc_info.value).set_files(str(local))
                await page.wait_for_timeout(2500)
                try:
                    img = modal.locator(
                        "img[src*='dingyue'], img[src*='126.net'], img"
                    ).first
                    if await img.is_visible(timeout=3_000):
                        await img.click(timeout=3_000)
                except Exception:  # noqa: BLE001
                    pass
                confirm = modal.locator(
                    ".ne-modal-footer button.ne-button-color-primary, "
                    "button.ne-button-color-primary"
                ).first
                try:
                    await confirm.click(timeout=8_000)
                except Exception:  # noqa: BLE001
                    for label in ("确定", "确认", "完成", "使用"):
                        try:
                            btn = modal.locator("button").filter(
                                has_text=re.compile(rf"^{label}$")
                            ).first
                            if await btn.is_visible(timeout=800):
                                await btn.click(timeout=5_000)
                                break
                        except Exception:  # noqa: BLE001
                            continue
                await page.wait_for_timeout(1000)
                try:
                    await modal.wait_for(state="hidden", timeout=8_000)
                except Exception:  # noqa: BLE001
                    await self._dismiss_blocking_modals(page)
                result.log(f"封面图已上传（第 {i + 1}/{times} 张）")
            except Exception as exc:  # noqa: BLE001
                if i == 0:
                    raise PlatformApiError(f"封面上传失败：{exc}") from exc
                result.log(f"第 {i + 1} 张封面上传失败：{exc}", level="warning")
                break

    async def _wait_publish_success(
        self,
        page: Page,
        result: PublishResult,
        *,
        timeout_s: float = 90,
        publish_api: dict[str, Any] | None = None,
    ) -> str:
        """点击发布后：优先认 publishV2 成功；其次文章链接 / 离开编辑页。"""
        deadline = time.monotonic() + timeout_s
        last_hint = ""
        publish_api = publish_api if publish_api is not None else {}

        def _url_from_publish_api() -> str | None:
            parsed = publish_api.get("parsed")
            if not isinstance(parsed, dict):
                return None
            code = parsed.get("code")
            if code not in (1, "1", 200, "200"):
                return None
            data = parsed.get("data")
            doc_id = ""
            if isinstance(data, str):
                m = re.search(r"docId=([A-Za-z0-9_-]+)", data)
                if m:
                    doc_id = m.group(1)
            elif isinstance(data, dict):
                doc_id = str(data.get("docId") or data.get("articleId") or "")
            if doc_id:
                return f"https://www.163.com/dy/article/{doc_id}.html"
            # 有成功码但没有 docId，仍视为成功，用当前页兜底
            return "published"

        while time.monotonic() < deadline:
            api_url = _url_from_publish_api()
            if api_url:
                if api_url == "published":
                    result.log("publishV2 返回成功（无 docId）")
                    return page.url
                result.log(f"publishV2 成功，文章链接：{api_url}")
                return api_url

            parsed = publish_api.get("parsed")
            if isinstance(parsed, dict) and parsed:
                code = parsed.get("code")
                if code not in (1, "1", 200, "200", None, ""):
                    raise PlatformApiError(
                        f"网易号发布接口失败：{parsed.get('msg') or parsed}"
                    )

            url = page.url or ""
            # 校验/错误提示
            try:
                body_text = await page.locator("body").inner_text(timeout=1_000)
            except Exception:  # noqa: BLE001
                body_text = ""
            for bad in (
                "请上传封面",
                "请选择封面",
                "请选择声明",
                "请填写声明",
                "请完善封面",
                "封面不能为空",
                "正文中至少上传一张图片",
                "发布失败",
                "提交失败",
                "文档导入只支持",
            ):
                if bad in body_text:
                    # 若 API 已成功，提示可能是残留，不算失败
                    if _url_from_publish_api():
                        break
                    raise PlatformApiError(f"网易号发布被拦截：{bad}")

            # 弹层错误
            try:
                modal = page.locator(".ne-modal, .ne-message, .ne-notification").first
                if await modal.is_visible(timeout=300):
                    mtext = ((await modal.inner_text(timeout=500)) or "").strip()
                    if any(
                        k in mtext
                        for k in ("失败", "请上传", "请选择", "不能为空", "拦截", "至少上传")
                    ):
                        if not _url_from_publish_api():
                            raise PlatformApiError(f"网易号发布被拦截：{mtext[:80]}")
            except PlatformApiError:
                raise
            except Exception:  # noqa: BLE001
                pass

            # 成功弹层里的文章链接
            for sel in (
                "a[href*='www.163.com/dy/article']",
                "a[href*='dy.163.com']",
                ".ne-modal a[href*='article']",
            ):
                try:
                    loc = page.locator(sel).first
                    if await loc.is_visible(timeout=500):
                        href = await loc.get_attribute("href")
                        if href and "http" in href:
                            result.log(f"已拿到文章链接：{href[:100]}")
                            return href
                except Exception:  # noqa: BLE001
                    continue

            if "article-publish" not in url and "login.html" not in url:
                if any(
                    k in url
                    for k in ("/dy/article/", "article-preview", "#/article", "#/home")
                ):
                    result.log(f"发布后跳转：{url}")
                    if "article-preview" in url or "/dy/article/" in url:
                        return url

            # 点「查看文章 / 知道了」
            for sel in (
                "button:has-text('查看文章')",
                "a:has-text('查看文章')",
                "button:has-text('知道了')",
                "text=发布成功",
            ):
                try:
                    loc = page.locator(sel).first
                    if await loc.is_visible(timeout=400):
                        last_hint = sel
                        if "查看" in sel:
                            await loc.click(timeout=3_000)
                            await page.wait_for_timeout(1500)
                except Exception:  # noqa: BLE001
                    continue

            await page.wait_for_timeout(1500)

        api_url = _url_from_publish_api()
        if api_url and api_url != "published":
            return api_url
        if api_url == "published":
            return page.url

        # 仍停在编辑页 = 假成功，明确失败
        if "article-publish" in (page.url or ""):
            api_msg = ""
            parsed = publish_api.get("parsed")
            if isinstance(parsed, dict) and parsed:
                api_msg = f"（publishV2: {parsed.get('code')} {parsed.get('msg')}）"
            elif publish_api.get("body"):
                api_msg = f"（publishV2 原始响应: {str(publish_api.get('body'))[:120]}）"
            else:
                api_msg = "（未捕获到 publishV2，多半被页面校验拦住未真正提交）"
            page_hint = ""
            try:
                body_text = await page.locator("body").inner_text(timeout=1_000)
                for bad in (
                    "保存失败",
                    "发布失败",
                    "请上传封面",
                    "请选择声明",
                    "正文中至少上传一张图片",
                    "请完善封面",
                ):
                    if bad in (body_text or ""):
                        page_hint = f"；页面提示：{bad}"
                        break
            except Exception:  # noqa: BLE001
                pass
            raise PlatformApiError(
                "点击发布后仍停留在编辑页，未生成文章链接。"
                "请检查封面/声明是否已按后台要求填写后重试"
                + (f"（页面提示相关：{last_hint}）" if last_hint else "")
                + api_msg
                + page_hint
            )
        return page.url

    def _prepare_body_html(
        self, content: str, *, title: str = "", keep_images: bool = False
    ) -> str:
        """清理会打崩网易编辑器的内容：去掉重复 h1；可选保留 img 供按位插图。"""
        html = (content or "").strip()
        if not html:
            return "<p></p>"
        # 标题已单独填写，去掉正文里同名 h1
        if title:
            html = re.sub(
                rf"<h1[^>]*>\s*{re.escape(title)}\s*</h1>",
                "",
                html,
                count=1,
                flags=re.I,
            )
        html = re.sub(r"<h1(\s[^>]*)?>", "<h2>", html, flags=re.I)
        html = re.sub(r"</h1>", "</h2>", html, flags=re.I)
        if not keep_images:
            # 旧路径：去掉本地图，避免编辑器异常
            html = re.sub(
                r'<img\b[^>]*src=["\'][^"\']*/uploads/[^"\']+["\'][^>]*/?>',
                "",
                html,
                flags=re.I,
            )
        html = re.sub(r"(?:<p>\s*</p>\s*){2,}", "<p></p>", html, flags=re.I)
        return html.strip() or "<p></p>"

    async def _footer_ready(self, page: Page) -> bool:
        try:
            loc = page.locator(".post-footer button.ne-button-color-primary").first
            return await loc.is_visible(timeout=3_000)
        except Exception:  # noqa: BLE001
            return False

    async def _paste_netease_html(
        self, page: Page, html: str, *, clear: bool = True
    ) -> bool:
        """网易新版编辑器不能用 insertHTML/innerHTML（会白屏丢掉底部栏）。

        优先派发 clipboard paste 事件；失败再退到纯文本 insert_text。
        clear=False 时追加到文末，用于按位插图时分段粘贴。
        """
        editor = None
        for selector in self.body_selectors:
            loc = page.locator(selector).first
            try:
                if await loc.is_visible(timeout=2_000):
                    editor = loc
                    break
            except Exception:  # noqa: BLE001
                continue
        if editor is None:
            return False

        await editor.click(timeout=8_000)
        await page.wait_for_timeout(200)
        try:
            if clear:
                await page.keyboard.press("Control+A")
                await page.wait_for_timeout(100)
                await page.keyboard.press("Backspace")
            else:
                await page.keyboard.press("Control+End")
                await page.wait_for_timeout(80)
        except Exception:  # noqa: BLE001
            pass

        # 仅空白占位（初始化清空）时直接视为成功
        plain_probe = re.sub(r"<[^>]+>", "", html or "").strip()
        if clear and not plain_probe and "<img" not in (html or "").lower():
            return await self._footer_ready(page)

        ok = await page.evaluate(
            """(html) => {
              const pick = () =>
                document.querySelector('.public-DraftEditor-content') ||
                document.querySelector('.ProseMirror') ||
                document.querySelector('.ql-editor') ||
                document.querySelector('div.ne-editor-body') ||
                document.querySelector('div[contenteditable=\"true\"]');
              const el = pick();
              if (!el) return false;
              el.focus();
              const plain = (() => {
                const tmp = document.createElement('div');
                tmp.innerHTML = html;
                return (tmp.innerText || tmp.textContent || '').trim();
              })();
              try {
                const dt = new DataTransfer();
                dt.setData('text/html', html);
                dt.setData('text/plain', plain);
                const evt = new ClipboardEvent('paste', {
                  bubbles: true,
                  cancelable: true,
                  clipboardData: dt,
                });
                const cancelled = !el.dispatchEvent(evt);
                const len = (el.innerText || '').trim().length;
                if (len > 0) return true;
                if (typeof InputEvent !== 'undefined') {
                  el.dispatchEvent(new InputEvent('beforeinput', {
                    bubbles: true, cancelable: true,
                    inputType: 'insertFromPaste', data: plain,
                  }));
                }
                return (el.innerText || '').trim().length > 0 || cancelled;
              } catch (e) {
                return false;
              }
            }""",
            html,
        )
        await page.wait_for_timeout(500 if clear else 350)
        if ok and await self._footer_ready(page):
            try:
                text_len = await page.evaluate(
                    """() => {
                      const el = document.querySelector('.public-DraftEditor-content') ||
                        document.querySelector('.ProseMirror') ||
                        document.querySelector('div[contenteditable=\"true\"]');
                      return (el?.innerText || '').trim().length;
                    }"""
                )
                if int(text_len or 0) > 0 or not clear:
                    if clear:
                        logger.info(f"[网易号] 剪贴板粘贴正文成功，约 {text_len} 字")
                    return True
            except Exception:  # noqa: BLE001
                if await self._footer_ready(page):
                    return True

        if not await self._footer_ready(page):
            logger.error("[网易号] 粘贴后底部栏消失，编辑器疑似崩溃")
            return False

        plain = re.sub(r"<br\s*/?>", "\n", html, flags=re.I)
        plain = re.sub(r"</p\s*>", "\n\n", plain, flags=re.I)
        plain = re.sub(r"</h[1-6]\s*>", "\n\n", plain, flags=re.I)
        plain = re.sub(r"<[^>]+>", "", plain)
        plain = re.sub(r"\n{3,}", "\n\n", plain).strip()
        if not plain:
            return not clear or await self._footer_ready(page)
        try:
            await editor.click(timeout=5_000)
            if clear:
                await page.keyboard.press("Control+A")
                await page.keyboard.press("Backspace")
            else:
                await page.keyboard.press("Control+End")
            chunk = 400
            for i in range(0, len(plain), chunk):
                await page.keyboard.insert_text(plain[i : i + chunk])
                await page.wait_for_timeout(50)
            await page.wait_for_timeout(400)
            if await self._footer_ready(page):
                if clear:
                    logger.info("[网易号] 已用纯文本方式写入正文")
                return True
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[网易号] 纯文本写入失败：{exc}")
        return False

    async def _click_exact_footer_button(
        self, page: Page, *, prefer_draft: bool = False
    ) -> bool:
        """点击底部栏精确按钮，避免 has-text('发布') 命中「定时发布」。"""
        import re

        root = page.locator(".post-footer, .post-footer__container-right")
        try:
            if await root.count() == 0:
                root = page.locator("body")
        except Exception:  # noqa: BLE001
            root = page.locator("body")

        if prefer_draft:
            for sel in (
                ".post-footer__container-left-save",
                "button:has-text('保存')",
                "span:has-text('保存')",
            ):
                try:
                    loc = page.locator(sel).first
                    if await loc.is_visible(timeout=1_200):
                        await loc.click(timeout=5_000)
                        return True
                except Exception:  # noqa: BLE001
                    continue
            return False

        # 优先主色「发布」按钮
        candidates = (
            root.locator("button.ne-button-color-primary"),
            page.locator(
                ".post-footer__container-right button.ne-button-color-primary"
            ),
            page.locator("button.ne-button-color-primary"),
            page.get_by_role("button", name=re.compile(r"^发布$")),
        )
        for loc in candidates:
            try:
                btn = loc.filter(has_text=re.compile(r"^发布$")).first
                if await btn.is_visible(timeout=1_500):
                    await btn.scroll_into_view_if_needed(timeout=2_000)
                    await btn.click(timeout=8_000)
                    logger.info("[网易号] 已点击底部「发布」按钮")
                    return True
            except Exception:  # noqa: BLE001
                continue
        # 再退一步：footer 里最后一个包含「发布」且不是「定时」的 button
        try:
            buttons = page.locator(".post-footer button")
            n = await buttons.count()
            for i in range(n - 1, -1, -1):
                text = (await buttons.nth(i).inner_text()).strip()
                if text == "发布":
                    await buttons.nth(i).click(timeout=8_000)
                    logger.info("[网易号] 已点击底部「发布」按钮(fallback)")
                    return True
        except Exception:  # noqa: BLE001
            pass
        return False

    async def _schedule_dialog_visible(self, page: Page) -> bool:
        for sel in (
            "text=定时发布",
            ".ne-modal:has-text('定时')",
            "[class*=schedule]:visible",
        ):
            try:
                if await page.locator(sel).first.is_visible(timeout=800):
                    # 底部本身就有「定时发布」按钮，需区分弹层
                    if "modal" in sel or "schedule" in sel:
                        return True
            except Exception:  # noqa: BLE001
                continue
        try:
            modal = page.locator(".ne-modal, .ne-dialog, [class*=Modal]").first
            if await modal.is_visible(timeout=600):
                text = await modal.inner_text(timeout=600)
                if "定时" in (text or ""):
                    return True
        except Exception:  # noqa: BLE001
            pass
        return False

    async def _dismiss_schedule_dialog(self, page: Page) -> None:
        for sel in (
            ".ne-modal button:has-text('取消')",
            ".ne-dialog button:has-text('取消')",
            "button:has-text('取消')",
            ".ne-modal [aria-label='Close']",
        ):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=800):
                    await loc.click(timeout=3_000)
                    await page.wait_for_timeout(500)
                    return
            except Exception:  # noqa: BLE001
                continue

    async def check_login(
        self, account_id: int, credentials: dict[str, Any]
    ) -> LoginState:
        """无头检测：打开新版首页并严格校验会话，失败不连环跳旧站。"""
        from app.services.browser import has_profile

        key = self.profile_key(account_id)
        if not has_profile(key):
            return LoginState(False, f"还没登录过 {self.name}，请点「登录」")

        try:
            async with self.session(account_id, headless=True) as (context, page):
                wid = self._resolve_wemedia_id(credentials)
                home = self._home_url_for(wid)
                await page.goto(home, wait_until="domcontentloaded", timeout=45_000)
                if await self._mp_session_ready(context, page, settle_s=5):
                    summary = await self._cookie_summary(context)
                    return LoginState(
                        True,
                        f"{self.name} 登录态有效（{summary}）",
                    )
                if await self._on_mp_login_page(page):
                    summary = await self._cookie_summary(context)
                    return LoginState(
                        False,
                        f"{self.name} 会话无效（仍回到 login.html，{summary}），请重新登录",
                    )
                summary = await self._cookie_summary(context)
                return LoginState(
                    False,
                    f"{self.name} 未形成可复用后台会话（{summary}），请重新登录",
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[{key}] 检测登录态失败: {exc}")
            return LoginState(False, f"检测登录态失败：{exc}")
