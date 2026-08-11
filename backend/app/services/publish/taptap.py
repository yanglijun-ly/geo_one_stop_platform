"""TapTap 发布器：浏览器登录 + 创作者中心编辑页 DOM 投递。"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.async_api import BrowserContext, Page

from app.core.logging import logger
from app.models.enums import PublishPlatform
from app.schemas.publish import CredentialField
from app.services.publish.base import PublishContext, PublishResult
from app.services.publish.browser import BrowserPublisher, PlatformApiError
from app.services.publish.dom_utils import click_first_visible, fill_first_visible, paste_html
from app.services.publish.html import MEDIA_MP_PROFILE
from app.services.publish.media import local_upload_path, resolve_cover

CREATOR_HOME = "https://www.taptap.cn/creator"
EDITOR_BASE = "https://www.taptap.cn/creator/edit"

_IMG_TAG_RE = re.compile(
    r"""<img\b[^>]*?\bsrc\s*=\s*['"]([^'"]+)['"][^>]*/?>""",
    flags=re.I | re.S,
)

_CONTENT_TYPE_LABEL = {
    "topic": "发长帖",
    "moment": "发图文",
}

_TITLE_LIMIT = {
    "topic": 30,
    "moment": 20,
}

_IMG_TAG_RE = re.compile(
    r"""<img\b[^>]*\bsrc\s*=\s*['"]([^'"]+)['"][^>]*/?>""",
    re.I,
)


class TapTapPublisher(BrowserPublisher):
    platform = PublishPlatform.TAPTAP
    name = "TapTap"
    implemented = True
    # 官网当前默认短信/邮箱验证码；若页面出现密码框则会自动填写
    login_with_password = False
    max_title_length = 30
    supports_markdown = True
    supports_cover = True
    supports_tags = True
    notes = (
        "点「登录」会先点首页右上角头像入口进入 accounts 登录页，"
        "自动勾选协议并填写手机号/邮箱；当前网页端多为验证码登录，"
        "验证码需手动完成。若配置了密码且页面出现密码框，会一并填写。"
        "发文走创作者中心「发长帖/发图文」编辑页，不要停在创作首页。"
    )

    login_url = "https://www.taptap.cn/"
    home_url = "https://www.taptap.cn/"
    accounts_login_url = "https://accounts.taptap.cn/login"
    # 默认进长帖编辑页（文章类内容）；可用选项改成图文
    editor_url = f"{EDITOR_BASE}?type=topic"
    html_profile = MEDIA_MP_PROFILE
    content_list_urls = ("https://www.taptap.cn/creator/contents",)

    title_selectors = (
        "input[placeholder*='有意义的标题']",
        "input[placeholder*='标题']",
        ".create-editor input.tap-input-base__input[type='text']",
        "input.tap-input-base__input[type='text']",
    )
    body_selectors = (
        ".tap-editor[contenteditable='true']",
        "div.tap-editor",
        ".create-editor [contenteditable='true']",
        "div[contenteditable='true']",
    )
    # 必须点编辑区底部的发布，避开左侧导航「发布」
    publish_button_selectors = (
        "button.tap-button__editor.tap-button--primary:has-text('发布')",
        ".config-bottom button.tap-button--primary:has-text('发布')",
        ".editor-post-footer button.tap-button--primary:has-text('发布')",
        ".config-bottom__right button.tap-button--primary:has-text('发布')",
    )
    draft_button_selectors = (
        ".config-bottom__fixed-info-save",
        ".config-bottom__fixed-info-save:has-text('保存草稿')",
        "div.config-bottom__fixed-info-save",
        "text=保存草稿",
    )

    # 右上角头像菜单里的登录入口（无「登录」文案，是 /auth/login-by-accounts 链接）
    header_login_selectors: tuple[str, ...] = (
        ".user-avatar-with-menu a[href*='/auth/login-by-accounts']",
        "a[href*='/auth/login-by-accounts']",
        "a[href*='accounts.taptap'][href*='login']",
    )
    agree_selectors: tuple[str, ...] = (
        ".check-terms_box.tap-checkbox",
        ".login-page__content__login-checkbox .tap-checkbox",
        ".check-terms_box",
    )
    password_tab_selectors = (
        "text=密码登录",
        "text=账号密码登录",
        "button:has-text('密码登录')",
        "div:has-text('密码登录')",
    )
    username_selector = (
        "input[type='tel'][placeholder*='手机'], "
        "input.tap-input-base__input[type='tel'], "
        "input[type='email'][placeholder*='邮箱'], "
        "input[type='email']"
    )
    password_selector = "input[type='password']"
    submit_selectors = (
        "button.login-page__content__login-button:not(.tap-button--disabled)",
        "button.login-page__content__login-button",
        "button.tap-button--primary:has-text('登录')",
    )

    def option_fields(self) -> list[CredentialField]:
        return [
            self.publish_mode_field(),
            CredentialField(
                key="content_type",
                label="内容类型",
                type="select",
                default="topic",
                options=[
                    {"label": "发长帖（适合文章）", "value": "topic"},
                    {"label": "发图文", "value": "moment"},
                ],
                help_text="对应创作者中心编辑页顶部 Tab。长文请选「发长帖」。",
            ),
            CredentialField(
                key="use_cover",
                label="上传封面",
                type="switch",
                default=True,
                help_text="仅长帖有效。开启后使用下方封面图；未上传则尝试文章自带封面。",
            ),
            CredentialField(
                key="cover_image",
                label="封面图",
                type="image",
                help_text="长帖封面，建议 16:9。开启「上传封面」后生效。",
            ),
            CredentialField(
                key="group_id",
                label="发布板块提示",
                type="text",
                help_text="可选备注。实际发帖论坛请在编辑页「发布至论坛」中确认。",
            ),
        ]

    def _content_type(self, ctx: PublishContext) -> str:
        value = str(ctx.option("content_type", "topic") or "topic").strip()
        return value if value in _CONTENT_TYPE_LABEL else "topic"

    def _editor_url_for(self, content_type: str) -> str:
        return f"{EDITOR_BASE}?type={content_type}"

    async def _goto_accounts_login(self, page: Page, href: str | None = None) -> None:
        target = urljoin(page.url, href) if href else self.accounts_login_url
        await page.goto(target, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(1500)

    async def prepare_login_page(self, page: Page) -> None:
        """从首页右上角头像登录入口进入 accounts 登录页。"""
        if "accounts.taptap." in page.url and await page.locator(
            "input[type='tel'], input[type='email'], input[type='password']"
        ).count():
            return

        for selector in self.header_login_selectors:
            loc = page.locator(selector).first
            try:
                if await loc.count() == 0:
                    continue
                href = await loc.get_attribute("href")
                if not href:
                    continue
                try:
                    if await loc.is_visible(timeout=800):
                        await loc.click(timeout=8_000)
                        await page.wait_for_timeout(2000)
                        if "accounts.taptap." in page.url or await page.locator(
                            "input[type='tel'], input[type='email']"
                        ).count():
                            return
                except Exception:  # noqa: BLE001
                    pass
                await self._goto_accounts_login(page, href)
                return
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"TapTap 右上角登录入口失败 ({selector}): {exc}")

        await self._goto_accounts_login(page)

    async def _accept_terms(self, page: Page) -> None:
        for selector in self.agree_selectors:
            try:
                box = page.locator(selector).first
                if await box.is_visible(timeout=2_000):
                    await box.click(timeout=5_000)
                    await page.wait_for_timeout(300)
                    return
            except Exception:  # noqa: BLE001
                continue

    async def fill_login_form(self, page: Page, username: str, password: str) -> None:
        """进入登录页后：勾选协议 →（邮箱则切邮箱登录）→ 填账号/密码 → 点登录。"""
        if "accounts.taptap." not in page.url:
            await self.prepare_login_page(page)

        await self._accept_terms(page)

        if "@" in username:
            switched = await click_first_visible(
                page,
                (
                    "text=老用户邮箱登录",
                    ".tap-input-group__error-wrap:has-text('邮箱')",
                    "text=邮箱登录",
                ),
            )
            if switched:
                await page.wait_for_timeout(800)

        if password:
            await self.switch_to_password_tab(page)

        account_selectors = (
            "input[type='email'][placeholder*='邮箱']",
            "input[type='email']",
            "input[type='tel'][placeholder*='手机']",
            "input.tap-input-base__input[type='tel']",
            "input[type='tel']",
            "input[placeholder*='手机']",
            "input[placeholder*='邮箱']",
            "input[type='text']",
        )
        filled_account = False
        for selector in account_selectors:
            try:
                box = page.locator(selector).first
                if await box.is_visible(timeout=2_000):
                    await box.fill(username, timeout=10_000)
                    filled_account = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if not filled_account:
            raise RuntimeError("找不到 TapTap 账号输入框，请在弹出的浏览器里手动输入")

        if password:
            try:
                pwd = page.locator(self.password_selector).first
                if await pwd.is_visible(timeout=2_000):
                    await pwd.fill(password, timeout=10_000)
            except Exception:  # noqa: BLE001
                logger.info("TapTap 当前登录页未出现密码框，将按验证码流程等待手动完成")

        await self._accept_terms(page)

        clicked = await click_first_visible(page, self.submit_selectors)
        if not clicked:
            try:
                await page.locator("button.login-page__content__login-button").first.click(
                    force=True, timeout=5_000
                )
            except Exception:  # noqa: BLE001
                pass

    async def detect_login(self, context: BrowserContext, page: Page) -> bool:
        """严格按页面 UI 判断，避免首页未渲染完时误判已登录。"""
        _ = context
        url = (page.url or "").lower()
        if "accounts.taptap." in url and "login" in url:
            return False
        if "taptap.cn" not in url and "taptap.com" not in url:
            return False

        # 创作者中心：有侧栏「创作首页/稿件管理」且无登录入口
        try:
            if "/creator" in url:
                if await page.locator("a[href*='/auth/login-by-accounts']").count():
                    return False
                for text in ("创作首页", "稿件管理", "发长帖", "发图文"):
                    try:
                        if await page.locator(f"text={text}").first.is_visible(
                            timeout=1_200
                        ):
                            return True
                    except Exception:  # noqa: BLE001
                        continue
        except Exception:  # noqa: BLE001
            pass

        try:
            await page.wait_for_selector(
                ".user-avatar-with-menu, a[href*='/auth/login-by-accounts']",
                timeout=10_000,
            )
        except Exception:  # noqa: BLE001
            return False

        if await page.locator("a[href*='/auth/login-by-accounts']").count() > 0:
            return False
        if await page.locator(
            "img.unlogin-img, .user-avatar-with-menu img[alt='login']"
        ).count() > 0:
            return False

        return await page.locator(".user-avatar-with-menu").count() > 0

    async def _editor_ready(self, page: Page) -> bool:
        try:
            title = page.locator(self.title_selectors[0]).first
            body = page.locator(self.body_selectors[0]).first
            return await title.is_visible(timeout=3_000) and await body.is_visible(
                timeout=3_000
            )
        except Exception:  # noqa: BLE001
            return False

    async def _open_editor(self, page: Page, *, content_type: str) -> str:
        url = self._editor_url_for(content_type)
        logger.info(f"[TapTap] 打开发文页：{url}")
        await page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3000)

        if "accounts.taptap" in (page.url or "") or "login" in (page.url or "").lower():
            raise PlatformApiError("未进入 TapTap 发文页（被重定向到登录页），请重新登录")

        if await self._editor_ready(page):
            return page.url

        # 直达失败：创作首页点「发布」再切 Tab
        logger.warning("[TapTap] 直达编辑页失败，尝试创作首页「发布」入口")
        await page.goto(CREATOR_HOME, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(2000)
        opened = False
        for sel in (
            "a.publish-button__router",
            "a[href*='/creator/edit']",
            ".page-nav__menu-item-button:has-text('发布')",
        ):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=2_000):
                    await loc.click(timeout=5_000)
                    opened = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if not opened:
            raise PlatformApiError("找不到 TapTap「发布」入口")
        await page.wait_for_timeout(2500)

        label = _CONTENT_TYPE_LABEL.get(content_type, "发长帖")
        try:
            tab = page.locator("a.creator-publish__tab, .creator-publish__tab").filter(
                has_text=re.compile(rf"^{re.escape(label)}$")
            ).first
            if await tab.is_visible(timeout=2_000):
                await tab.click(timeout=5_000)
                await page.wait_for_timeout(2000)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[TapTap] 切换 {label} Tab 失败：{exc}")

        if not await self._editor_ready(page):
            raise PlatformApiError(
                f"未进入 TapTap 编辑页（当前 {page.url}）。请确认登录有效且创作者中心可用"
            )
        await self._dismiss_editor_dialogs(page, prefer_fresh=True)
        return page.url

    async def _dismiss_editor_dialogs(
        self, page: Page, *, prefer_fresh: bool = True
    ) -> None:
        """关掉「继续编辑上次内容」「选择论坛」等遮挡弹层。"""
        for _ in range(4):
            closed = False
            # 上次未发布内容
            try:
                dlg = page.locator("body").filter(
                    has_text=re.compile(r"未发布的内容|继续编辑")
                )
                if await page.get_by_text("继续编辑", exact=False).first.is_visible(
                    timeout=600
                ):
                    if prefer_fresh:
                        btn = page.get_by_text("忽略", exact=True).first
                        if await btn.is_visible(timeout=500):
                            await btn.click(timeout=3_000)
                            closed = True
                        else:
                            await page.get_by_text("继续编辑", exact=False).first.click(
                                timeout=3_000
                            )
                            closed = True
                    else:
                        await page.get_by_text("继续编辑", exact=False).first.click(
                            timeout=3_000
                        )
                        closed = True
                    await page.wait_for_timeout(600)
            except Exception:  # noqa: BLE001
                pass
            # 选择论坛引导
            try:
                direct = page.get_by_text("直接发布", exact=True).first
                if await direct.is_visible(timeout=500):
                    await direct.click(timeout=3_000)
                    closed = True
                    await page.wait_for_timeout(600)
            except Exception:  # noqa: BLE001
                pass
            if not closed:
                break

    async def _wait_autosave_idle(self, page: Page, *, timeout_s: float = 45) -> bool:
        """等到底部不再显示「保存中…」。"""
        import time

        deadline = time.monotonic() + timeout_s
        saw_saving = False
        while time.monotonic() < deadline:
            try:
                footer = (
                    await page.locator(".config-bottom").first.inner_text(timeout=800)
                ) or ""
            except Exception:  # noqa: BLE001
                footer = ""
            if "保存中" in footer:
                saw_saving = True
                await page.wait_for_timeout(800)
                continue
            if saw_saving or "请先填写标题" not in footer:
                return True
            await page.wait_for_timeout(600)
        return False

    async def _editor_body_len(self, page: Page) -> int:
        try:
            return int(
                await page.evaluate(
                    """() => {
                      const el = document.querySelector(
                        '.tap-editor[contenteditable="true"], .tap-editor'
                      );
                      if (!el) return 0;
                      const t = (el.innerText || '').replace(/添加正文/g, '').trim();
                      return t.length;
                    }"""
                )
            )
        except Exception:  # noqa: BLE001
            return 0

    def _split_html_by_images(self, html: str) -> list[tuple[str, str | None]]:
        text = html or ""
        parts: list[tuple[str, str | None]] = []
        last = 0
        for match in _IMG_TAG_RE.finditer(text):
            parts.append((text[last : match.start()], match.group(1)))
            last = match.end()
        parts.append((text[last:], None))
        return parts

    def _strip_img_tags(self, html: str) -> str:
        return re.sub(r"<img\b[^>]*/?>", "", html or "", flags=re.I)

    async def _resolve_body_image(
        self, context: BrowserContext, src: str
    ) -> Path | None:
        import hashlib
        from app.core.config import BACKEND_DIR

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
        if value.startswith(("http://", "https://")):
            try:
                resp = await context.request.get(value, timeout=60_000)
                if not resp.ok:
                    return None
                data = await resp.body()
                suffix = Path(urlparse(value).path).suffix or ".jpg"
                if len(suffix) > 5:
                    suffix = ".jpg"
                tmp = (
                    BACKEND_DIR
                    / "data"
                    / "uploads"
                    / f"_taptap_body_{hashlib.md5(data).hexdigest()[:12]}{suffix}"
                )
                tmp.parent.mkdir(parents=True, exist_ok=True)
                if not tmp.is_file():
                    tmp.write_bytes(data)
                return tmp
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[TapTap] 正文图下载失败：{exc}")
                return None
        return None

    async def _upload_inline_image(self, page: Page, local: Path) -> bool:
        """通过工具栏隐藏 file input 插入正文图（勿与封面 input 混淆）。"""
        before = await page.locator(".tap-editor-image").count()
        file_input = page.locator(
            ".tap-editor-toolbar-item input[type=file][accept='image/*'], "
            ".tap-editor-toolbar-item input[type=file][accept*='image']"
        ).first
        try:
            if await file_input.count() == 0:
                # 兜底：页面上第一个非封面的 image file input
                inputs = page.locator("input[type=file][accept*='image']")
                n = await inputs.count()
                for i in range(n):
                    inp = inputs.nth(i)
                    cls = (await inp.get_attribute("class")) or ""
                    if "cover-upload" in cls:
                        continue
                    file_input = inp
                    break
            async with page.expect_response(
                lambda r: (
                    r.request.method == "POST"
                    and (
                        "upload.qiniup.com" in r.url
                        or "image-upload-token" in r.url
                    )
                ),
                timeout=60_000,
            ):
                await file_input.set_input_files(str(local), timeout=15_000)
        except Exception:  # noqa: BLE001
            try:
                await file_input.set_input_files(str(local), timeout=15_000)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[TapTap] 正文插图失败：{exc}")
                return False
        # 等 blob 节点出现
        for _ in range(20):
            await page.wait_for_timeout(500)
            after = await page.locator(".tap-editor-image").count()
            if after > before:
                return True
        return await page.locator(".tap-editor-image").count() > before

    async def _paste_body(
        self, page: Page, html: str, *, clear: bool = True
    ) -> bool:
        """TapTap 正文是 Slate 编辑器：insertHTML 只改 DOM，必须走剪贴板 paste。"""
        # 禁止把本地 /uploads 图直接塞进 HTML，否则会变成「上传失败的内容」
        html = self._strip_img_tags(html)
        editor = page.locator(
            ".tap-editor[contenteditable='true'], .tap-editor, "
            "[contenteditable='true']"
        ).first
        if not await editor.count():
            return False
        await editor.click(timeout=8_000)
        await page.wait_for_timeout(200)
        try:
            if clear:
                await page.keyboard.press("Control+A")
            else:
                await page.keyboard.press("Control+End")
            await page.wait_for_timeout(80)
        except Exception:  # noqa: BLE001
            pass

        before_len = 0 if clear else await self._editor_body_len(page)
        ok = await page.evaluate(
            """([html, clear]) => {
              const el = document.querySelector(
                '.tap-editor[contenteditable="true"], .tap-editor, [contenteditable="true"]'
              );
              if (!el) return false;
              el.focus();
              if (clear) {
                try { document.execCommand('selectAll', false); } catch (e) {}
              }
              const plain = String(html || '')
                .replace(/<br\\s*\\/?>/gi, '\\n')
                .replace(/<\\/p>/gi, '\\n')
                .replace(/<[^>]+>/g, '')
                .replace(/&nbsp;/g, ' ')
                .replace(/&lt;/g, '<')
                .replace(/&gt;/g, '>')
                .replace(/&amp;/g, '&')
                .trim();
              if (!plain && !/<[a-z]/i.test(html || '')) return false;
              const dt = new DataTransfer();
              dt.setData('text/html', html);
              dt.setData('text/plain', plain);
              el.dispatchEvent(new ClipboardEvent('paste', {
                bubbles: true, cancelable: true, clipboardData: dt,
              }));
              const t = (el.innerText || '').replace(/添加正文/g, '').trim();
              return t.length > 0;
            }""",
            [html, clear],
        )
        await page.wait_for_timeout(500)
        if await self._editor_body_len(page) > before_len:
            return True
        if clear and await self._editor_body_len(page) > 0:
            return True

        plain = re.sub(r"<[^>]+>", "", html or "")
        plain = (
            plain.replace("&nbsp;", " ")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&amp;", "&")
            .strip()
        )
        if not plain:
            return bool(ok)
        await editor.click(timeout=5_000)
        if clear:
            await page.keyboard.press("Control+A")
        else:
            await page.keyboard.press("Control+End")
        await page.keyboard.type(plain[:2000], delay=5)
        await page.wait_for_timeout(400)
        return await self._editor_body_len(page) > before_len or (
            clear and await self._editor_body_len(page) > 0
        )

    async def _write_body_with_inline_images(
        self,
        context: BrowserContext,
        page: Page,
        html: str,
        result: PublishResult,
        *,
        max_images: int = 8,
    ) -> None:
        parts = self._split_html_by_images(html)
        img_total = sum(1 for _, src in parts if src)
        result.log(f"按位插图：文字段 {len(parts)}，图片 {img_total}")
        logger.info(f"[TapTap] 按位插图：文字段 {len(parts)}，图片 {img_total}")

        # 清空
        editor = page.locator(".tap-editor[contenteditable='true'], .tap-editor").first
        await editor.click(timeout=8_000)
        await page.keyboard.press("Control+A")
        await page.keyboard.press("Backspace")
        await page.wait_for_timeout(300)

        inserted = 0
        first = True
        for text_html, img_src in parts:
            chunk = (text_html or "").strip()
            if chunk and not re.fullmatch(r"(<p>\s*(<br\s*/?>)?\s*</p>|\s*)", chunk, re.I):
                if not await self._paste_body(page, chunk, clear=first):
                    raise PlatformApiError("TapTap 正文文字段写入失败")
                first = False
                await page.wait_for_timeout(400)

            if not img_src:
                continue
            if inserted >= max_images:
                result.log(f"正文图超过 {max_images} 张，后续跳过", level="warning")
                continue
            local = await self._resolve_body_image(context, img_src)
            if local is None:
                result.log(f"正文图无法读取，跳过：{img_src[:80]}", level="warning")
                continue
            # 光标移到末尾再插图
            try:
                await editor.click(timeout=3_000)
                await page.keyboard.press("Control+End")
            except Exception:  # noqa: BLE001
                pass
            if not await self._upload_inline_image(page, local):
                raise PlatformApiError(
                    f"TapTap 正文插图失败：{local.name}。"
                    "本地 /uploads 图必须走工具栏上传，不能直接粘贴"
                )
            inserted += 1
            first = False
            result.log(f"已插入正文图：{local.name}")
            await page.wait_for_timeout(800)

        # 若全文无文字仅有图，至少保证有图；否则要有文字
        body_len = await self._editor_body_len(page)
        img_nodes = await page.locator(".tap-editor-image").count()
        if body_len < 2 and img_nodes == 0:
            # 无图时退回整篇（已剥 img）纯文字粘贴
            plain_html = self._strip_img_tags(html)
            if not await self._paste_body(page, plain_html, clear=True):
                raise PlatformApiError("TapTap 正文写入失败")
            body_len = await self._editor_body_len(page)
        if body_len < 2 and img_nodes == 0:
            raise PlatformApiError(
                "TapTap 正文未写入编辑器内部状态（页面可能仍显示占位「添加正文」）"
            )
        result.log(f"已写入正文（文字约 {body_len} 字，插图 {inserted}）")

    async def _resolve_cover_local(
        self, ctx: PublishContext, context: BrowserContext, result: PublishResult
    ):
        from pathlib import Path
        import hashlib
        from app.core.config import BACKEND_DIR

        cover = resolve_cover(ctx)
        if not cover:
            return None
        local = local_upload_path(cover)
        if local is not None and local.is_file():
            return local
        if cover.startswith(("http://", "https://")):
            try:
                resp = await context.request.get(cover, timeout=60_000)
                if not resp.ok:
                    result.log(f"封面下载失败 HTTP {resp.status}", level="warning")
                    return None
                data = await resp.body()
                suffix = Path(cover.split("?", 1)[0]).suffix or ".jpg"
                if len(suffix) > 5:
                    suffix = ".jpg"
                tmp = (
                    BACKEND_DIR
                    / "data"
                    / "uploads"
                    / f"_taptap_cover_{hashlib.md5(data).hexdigest()[:10]}{suffix}"
                )
                tmp.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_bytes(data)
                return tmp
            except Exception as exc:  # noqa: BLE001
                result.log(f"封面下载失败：{exc}", level="warning")
                return None
        result.log(f"封面图不可读，跳过：{cover[:80]}", level="warning")
        return None

    async def _upload_cover_if_needed(
        self,
        ctx: PublishContext,
        context: BrowserContext,
        page: Page,
        result: PublishResult,
        *,
        content_type: str,
    ) -> None:
        if content_type != "topic":
            return
        use_cover = ctx.option("use_cover", True)
        if use_cover in (False, "false", "0", 0, "off"):
            result.log("已关闭上传封面")
            return
        local = await self._resolve_cover_local(ctx, context, result)
        if local is None:
            result.log("未配置封面图，跳过封面上传", level="warning")
            return

        try:
            add_btn = page.locator(".editor-post-setting-cover-upload").get_by_text(
                "添加封面", exact=False
            ).first
            try:
                if await add_btn.is_visible(timeout=2_000):
                    await add_btn.click(timeout=5_000)
                    await page.wait_for_timeout(600)
            except Exception:  # noqa: BLE001
                try:
                    await page.get_by_text("添加封面", exact=False).first.click(
                        timeout=3_000
                    )
                    await page.wait_for_timeout(600)
                except Exception:  # noqa: BLE001
                    pass

            file_input = page.locator(
                "input.editor-post-setting-cover-upload__option-upload-button, "
                ".editor-post-setting-cover-upload input[type=file][accept*='image']"
            ).first
            uploaded = False
            if await file_input.count():
                try:
                    async with page.expect_response(
                        lambda r: (
                            r.request.method == "POST"
                            and (
                                "upload.qiniup.com" in r.url
                                or "image-upload" in r.url
                                or "send-file" in r.url
                            )
                        ),
                        timeout=60_000,
                    ):
                        await file_input.set_input_files(str(local), timeout=15_000)
                except Exception:  # noqa: BLE001
                    await file_input.set_input_files(str(local), timeout=15_000)
                uploaded = True
            else:
                upload_label = page.locator(
                    ".editor-post-setting-cover-upload"
                ).get_by_text("上传图片", exact=False).first
                async with page.expect_file_chooser(timeout=8_000) as fc:
                    await upload_label.click(timeout=5_000)
                await (await fc.value).set_files(str(local))
                uploaded = True

            if not uploaded:
                raise PlatformApiError("未找到封面上传入口")

            await page.wait_for_timeout(2000)
            # 裁剪确认
            for lab in ("确定", "确认", "完成", "使用"):
                try:
                    btn = page.locator(
                        ".tap-dialog button, .tap-modal button, .van-dialog button"
                    ).filter(has_text=re.compile(rf"^{lab}$")).first
                    if await btn.is_visible(timeout=800):
                        await btn.click(timeout=3_000)
                        await page.wait_for_timeout(800)
                        break
                except Exception:  # noqa: BLE001
                    continue
            result.log(f"封面已上传：{local.name}")
            logger.info(f"[TapTap] 封面已上传：{local.name}")
        except Exception as exc:  # noqa: BLE001
            raise PlatformApiError(f"TapTap 封面上传失败：{exc}") from exc

    async def _click_editor_publish(self, page: Page) -> bool:
        """点击编辑页底部主按钮「发布」，绝不点侧栏导航发布。"""
        for sel in self.publish_button_selectors:
            try:
                loc = page.locator(sel).first
                if not await loc.is_visible(timeout=1_500):
                    continue
                # 排除左侧导航
                cls = (await loc.get_attribute("class")) or ""
                if "page-nav" in cls or "publish-button__router" in cls:
                    continue
                await loc.click(timeout=8_000)
                logger.info("[TapTap] 已点击编辑页「发布」")
                return True
            except Exception:  # noqa: BLE001
                continue
        # 兜底：footer 内 primary
        try:
            loc = page.locator(
                ".config-bottom button.tap-button--primary, "
                "button.tap-button__editor.tap-button--primary"
            ).filter(has_text=re.compile(r"^发布$")).first
            if await loc.is_visible(timeout=2_000):
                await loc.click(timeout=8_000)
                logger.info("[TapTap] 已点击编辑页「发布」（兜底）")
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    async def _click_save_draft(self, page: Page) -> bool:
        for sel in self.draft_button_selectors:
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=1_500):
                    await loc.click(timeout=5_000)
                    logger.info("[TapTap] 已点击「保存草稿」")
                    return True
            except Exception:  # noqa: BLE001
                continue
        return False

    async def _wait_after_submit(
        self,
        page: Page,
        result: PublishResult,
        *,
        draft: bool,
        api_hits: list[dict],
        timeout_s: float = 60,
    ) -> str:
        import time
        import json as _json

        deadline = time.monotonic() + timeout_s

        def _api_error() -> str | None:
            for item in reversed(api_hits):
                url = str(item.get("url") or "")
                body = str(item.get("body") or "")
                # 只看真正的发布接口；草稿 create/update 失败另说
                if not any(
                    k in url
                    for k in ("publish-topic", "publish-moment", "/moment/v3/create-")
                ):
                    continue
                # moment-draft 的 create/update 不算发布错误
                if "moment-draft" in url and "publish" not in url:
                    continue
                try:
                    parsed = _json.loads(body) if body else {}
                except Exception:  # noqa: BLE001
                    parsed = {}
                if not isinstance(parsed, dict):
                    continue
                data = parsed.get("data")
                if isinstance(data, dict) and data.get("code") not in (None, 0, 1, "0", "1"):
                    msg = data.get("msg") or data.get("message") or data.get("error")
                    if msg:
                        return str(msg)
                if parsed.get("success") is False:
                    msg = (
                        (data.get("msg") if isinstance(data, dict) else None)
                        or parsed.get("msg")
                        or parsed.get("message")
                        or parsed.get("error")
                    )
                    if msg:
                        return str(msg)
                if item.get("status") and int(item["status"]) >= 400:
                    if isinstance(data, dict) and data.get("msg"):
                        return str(data["msg"])
            return None

        def _api_success() -> dict | None:
            for item in reversed(api_hits):
                url = str(item.get("url") or "")
                body = str(item.get("body") or "")
                status = item.get("status")
                if status and int(status) >= 400:
                    continue
                # 正式发布：仅 publish-topic / publish-moment
                # 切勿把 moment-draft/v1/create-topic、update-topic 当成发布成功
                is_publish = (
                    "publish-topic" in url
                    or "publish-moment" in url
                )
                is_draft_save = (
                    "moment-draft" in url
                    and "publish" not in url
                    and any(k in url for k in ("create-", "update-", "save", "upsert"))
                )
                if draft:
                    if is_publish or not is_draft_save:
                        continue
                else:
                    if not is_publish:
                        continue
                try:
                    parsed = _json.loads(body) if body else {}
                except Exception:  # noqa: BLE001
                    parsed = {}
                if isinstance(parsed, dict):
                    data = parsed.get("data")
                    if isinstance(data, dict):
                        if data.get("code") not in (None, 0, 1, "0", "1") and data.get("msg"):
                            continue
                        moment = data.get("moment") if isinstance(data.get("moment"), dict) else data
                        if isinstance(moment, dict) and (
                            moment.get("id_str") or moment.get("id")
                        ):
                            return {"url": url, "parsed": parsed}
                    if parsed.get("success") in (True, 1, "1") and data is not None:
                        return {"url": url, "parsed": parsed}
                if status in (200, 201) and '"moment"' in body and "id_str" in body:
                    return {"url": url, "body": body[:200]}
            return None

        saw_saving = False
        while time.monotonic() < deadline:
            err = _api_error()
            if err:
                raise PlatformApiError(f"TapTap 接口拒绝：{err}")

            hit = _api_success()
            if hit:
                result.log(f"接口确认提交成功：{str(hit.get('url') or '')[:120]}")
                url = page.url or ""
                return url

            # 发布后论坛引导
            if not draft:
                try:
                    direct = page.get_by_text("直接发布", exact=True).first
                    if await direct.is_visible(timeout=400):
                        await direct.click(timeout=3_000)
                        result.log("已选择「直接发布」（跳过论坛）")
                        await page.wait_for_timeout(1000)
                except Exception:  # noqa: BLE001
                    pass

            url = page.url or ""
            # 发布成功常见跳转：/moment/{id}
            if (not draft) and re.search(r"/moment/\d+", url):
                result.log(f"已跳转到动态页：{url}")
                return url

            try:
                body = await page.locator("body").inner_text(timeout=1_000)
            except Exception:  # noqa: BLE001
                body = ""
            try:
                footer = (
                    await page.locator(".config-bottom").first.inner_text(timeout=500)
                ) or ""
            except Exception:  # noqa: BLE001
                footer = ""
            if "保存中" in footer:
                saw_saving = True

            for bad in (
                "发布失败",
                "保存失败",
                "上传失败",
                "写点内容再发送",
                "上传失败的内容",
            ):
                if bad in body or bad in footer:
                    raise PlatformApiError(f"TapTap 被拦截：{bad}")

            # 弹窗：草稿中含有上传失败的内容
            if "上传失败的内容" in body or "请更改后重新提交" in body:
                raise PlatformApiError(
                    "TapTap：草稿中含有上传失败的内容。"
                    "正文本地图片须经工具栏上传，请重试"
                )

            if draft and any(
                k in body for k in ("保存成功", "已保存", "草稿已保存", "保存草稿成功")
            ):
                result.log("页面提示草稿保存成功")
                return url

            # 自动保存：出现过「保存中」后恢复空闲，且不再提示缺标题
            if (
                draft
                and saw_saving
                and "保存中" not in footer
                and "请先填写标题" not in footer
                and "失败" not in footer
            ):
                result.log("自动保存已完成（底部不再显示保存中）")
                return url

            if (not draft) and any(
                k in body for k in ("发布成功", "已发布", "提交成功")
            ):
                result.log("页面提示发布成功")
                return url

            # 正式发布：离开编辑页到稿件管理等才算成功
            if not draft and "/creator/edit" not in url and (
                "/creator" in url or "/moment/" in url
            ):
                result.log(f"发布后跳转：{url}")
                return url
            # 草稿：跳到稿件管理/草稿箱也可
            if draft and any(
                k in url for k in ("/creator/contents", "draft", "稿件")
            ):
                result.log(f"草稿保存后跳转：{url}")
                return url

            for sel in (
                "button:has-text('确定')",
                "button:has-text('确认')",
                "button:has-text('知道了')",
            ):
                try:
                    loc = page.locator(sel).first
                    if await loc.is_visible(timeout=400):
                        # 避免误点「选择论坛」相关
                        txt = ((await loc.inner_text()) or "").strip()
                        if txt in {"选择论坛"}:
                            continue
                        await loc.click(timeout=2_000)
                        await page.wait_for_timeout(800)
                except Exception:  # noqa: BLE001
                    continue

            await page.wait_for_timeout(1200)

        hit = _api_success()
        if hit:
            result.log(f"超时前接口已成功：{str(hit.get('url') or '')[:120]}")
            return page.url

        # 草稿：最后再看底部是否已空闲
        if draft:
            try:
                footer = (
                    await page.locator(".config-bottom").first.inner_text(timeout=800)
                ) or ""
            except Exception:  # noqa: BLE001
                footer = ""
            if (
                saw_saving
                and "保存中" not in footer
                and "请先填写标题" not in footer
                and "失败" not in footer
            ):
                result.log("超时前确认自动保存已空闲")
                return page.url

        # 严禁：仍停在编辑页却报成功（假成功的根因）
        if "/creator/edit" in (page.url or ""):
            raise PlatformApiError(
                "TapTap 提交后仍停在编辑页，未确认保存/发布成功。"
                "请检查标题、正文、封面是否已按页面要求填写；发布时若弹出论坛提示请选「直接发布」"
            )
        return page.url

    async def publish_via_dom(
        self, ctx: PublishContext, context: BrowserContext, page: Page
    ) -> PublishResult:
        result = PublishResult(success=False)
        content_type = self._content_type(ctx)
        title_limit = _TITLE_LIMIT.get(content_type, 30)
        editor_url = await self._open_editor(page, content_type=content_type)
        await self._dismiss_editor_dialogs(page, prefer_fresh=True)

        api_hits: list[dict] = []

        async def _on_resp(resp) -> None:
            try:
                if resp.request.method not in {"POST", "PUT"}:
                    return
                u = resp.url or ""
                if not any(
                    k in u
                    for k in (
                        "moment-draft",
                        "moment",
                        "topic",
                        "publish",
                        "draft",
                        "release",
                        "create-topic",
                        "publish-topic",
                    )
                ):
                    return
                if "google-analytics" in u or "qiniup.com" in u:
                    return
                try:
                    text = await resp.text()
                except Exception:  # noqa: BLE001
                    text = ""
                api_hits.append(
                    {"status": resp.status, "url": u[:300], "body": (text or "")[:800]}
                )
                logger.info(f"[TapTap] API {resp.status} {u[:140]}")
            except Exception:  # noqa: BLE001
                pass

        page.on("response", _on_resp)

        title = str(ctx.payload.get("title") or ctx.title or "未命名文章").strip()
        if len(title) > title_limit:
            title = title[:title_limit]
            result.log(f"标题已截断至 {title_limit} 字")
        content = str(ctx.payload.get("content") or ctx.content or "")

        if not await fill_first_visible(page, self.title_selectors, title):
            raise PlatformApiError(
                f"TapTap 找不到标题输入框（当前 {page.url}），页面可能已改版"
            )
        result.log(f"已填标题：{title}")

        await self._write_body_with_inline_images(context, page, content, result)
        await page.wait_for_timeout(800)
        await self._dismiss_editor_dialogs(page, prefer_fresh=False)

        await self._upload_cover_if_needed(
            ctx, context, page, result, content_type=content_type
        )
        # 等自动保存走完，避免卡在「保存中…」时点提交
        if not await self._wait_autosave_idle(page, timeout_s=50):
            result.log("等待自动保存超时，仍继续提交", level="warning")
        else:
            result.log("自动保存已空闲")

        # 提交前清掉草稿 create/update 命中，避免误判；只保留后续发布相关
        api_hits.clear()

        draft = ctx.as_draft()
        if draft:
            if not await self._click_save_draft(page):
                # 新版可能只靠自动保存；底部出现「已于 … 保存」即可
                try:
                    footer = (
                        await page.locator(".config-bottom").first.inner_text(timeout=800)
                    ) or ""
                except Exception:  # noqa: BLE001
                    footer = ""
                if "已于" in footer and "保存" in footer and "保存中" not in footer:
                    result.log("未点到保存草稿按钮，但页面显示已自动保存")
                else:
                    raise PlatformApiError(
                        "TapTap 找不到「保存草稿」。新版在编辑页左下角，请确认页面已加载"
                    )
            final_url = await self._wait_after_submit(
                page, result, draft=True, api_hits=api_hits
            )
            if "/creator/edit" in final_url:
                final_url = "https://www.taptap.cn/creator/contents"
            result.success = True
            result.url = final_url
            result.message = "TapTap 已存草稿（页面操作）"
            result.detail = {
                "mode": "dom",
                "draft": True,
                "content_type": content_type,
                "editor": editor_url,
                "api_hits": api_hits[-5:],
            }
            return result

        if not await self._click_editor_publish(page):
            raise PlatformApiError(
                "TapTap 找不到编辑页「发布」按钮（勿与左侧导航「发布」混淆）"
            )
        await page.wait_for_timeout(800)
        await self._dismiss_editor_dialogs(page, prefer_fresh=False)
        for sel in (
            "button:has-text('直接发布')",
            "text=直接发布",
            "button:has-text('确定发布')",
            "button:has-text('确认发布')",
        ):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=1_200):
                    await loc.click(timeout=3_000)
                    result.log(f"已点确认：{sel}")
                    await page.wait_for_timeout(800)
                    break
            except Exception:  # noqa: BLE001
                continue

        final_url = await self._wait_after_submit(
            page, result, draft=False, api_hits=api_hits, timeout_s=90
        )
        if "/creator/edit" in final_url:
            raise PlatformApiError(
                "TapTap 点击发布后仍停在编辑页，未确认发布成功"
            )
        result.success = True
        result.url = final_url
        result.message = "TapTap 已发布（页面操作）"
        result.detail = {
            "mode": "dom",
            "draft": False,
            "content_type": content_type,
            "editor": editor_url,
            "api_hits": api_hits[-5:],
        }
        result.log(f"mode=publish type={content_type} url={final_url}")
        logger.info(f"[TapTap] DOM 投递完成 type={content_type} url={final_url}")
        return result
