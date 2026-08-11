"""搜狐号发布器：浏览器登录 + 编辑页 DOM 投递。"""

from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from playwright.async_api import BrowserContext, Page

from app.core.logging import logger
from app.models.enums import PublishPlatform
from app.schemas.publish import CredentialField
from app.services.publish.base import PublishContext, PublishResult
from app.services.publish.browser import BrowserPublisher, PlatformApiError
from app.services.publish.dom_utils import click_first_visible, fill_first_visible, url_looks_logged_in
from app.services.publish.html import MEDIA_MP_PROFILE, make_summary
from app.services.publish.media import local_upload_path, resolve_cover

EDITOR_URL = (
    "https://mp.sohu.com/mpfe/v4/contentManagement/news/addarticle?contentStatus=1"
)
SOHU_UPLOAD_API = "https://mp.sohu.com/commons/front/outerUpload/image/file"
TOPIC_LIST_API = "https://mp.sohu.com/mpbp/bp/news/v4/label/topic/list"
_IMG_SRC_RE = re.compile(
    r"""<img\b[^>]*?\bsrc=["']([^"']+)["']""", flags=re.IGNORECASE
)

_INFO_SOURCE_LABELS: dict[str, str] = {
    "none": "无特别声明",
    "quote": "引用声明",
    "ai": "包含AI创作内容",
    "fiction": "包含虚构创作",
}


def _sniff_image(data: bytes) -> tuple[str, str]:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:2] == b"\xff\xd8":
        return "jpg", "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    return "jpg", "image/jpeg"


def _sohu_cdn(url: str) -> bool:
    lower = (url or "").lower()
    return "res.mp.sohu.com" in lower or "itc.cn" in lower


def _normalize_sohu_url(url: str) -> str:
    value = (url or "").strip()
    if value.startswith("//"):
        return "https:" + value
    return value


class SohuPublisher(BrowserPublisher):
    platform = PublishPlatform.SOHU
    name = "搜狐号"
    implemented = True
    login_with_password = False
    max_title_length = 72
    supports_markdown = True
    supports_cover = True
    notes = (
        "验证码登录。点「登录」后自动填手机号，请在弹出浏览器完成短信验证。"
        "发文默认直接发布，支持摘要/封面/话题/信息来源等侧栏配置。"
    )

    login_url = "https://mp.sohu.com/mpfe/v4/login"
    home_url = "https://mp.sohu.com/mpfe/v4/contentManagement/first/page"
    editor_url = EDITOR_URL
    content_list_urls = ("https://mp.sohu.com/mpfe/v4/contentManagement/first/page",)
    published_link_patterns = (r"www\.sohu\.com/a/\d+",)
    published_list_tab_selectors = (
        "text=已发布",
        "text=发布成功",
        ".el-tabs__item:has-text('已发布')",
    )
    html_profile = MEDIA_MP_PROFILE

    title_selectors = (
        ".publish-title input",
        "input[placeholder*='5-72']",
        "input[placeholder*='标题']",
    )
    body_selectors = (
        "#editor .ql-editor",
        ".ql-editor",
    )
    draft_button_selectors = (
        ".publish-report-btn.normal.negative-button",
        ".bottom-button .publish-report-btn.normal.negative-button",
        "button:has-text('存草稿')",
        "text=存草稿",
    )
    publish_button_selectors = (
        ".publish-report-btn.positive-button",
        ".publish-report-btn.active.positive-button",
        "button:has-text('发布')",
        "text=发布",
    )

    def option_fields(self) -> list[CredentialField]:
        return [
            self.publish_mode_field(),
            CredentialField(
                key="summary",
                label="摘要",
                type="textarea",
                placeholder="请输入摘要",
                help_text="可选，最多 120 字；留空则从正文自动截取。",
            ),
            CredentialField(
                key="cover_image",
                label="封面图",
                type="image",
                help_text="建议尺寸大于 450×300，高清非 GIF。",
            ),
            CredentialField(
                key="topic",
                label="话题",
                type="text",
                placeholder="请输入关键词搜索",
                help_text="可选。按关键词匹配搜狐推荐话题。",
            ),
            CredentialField(
                key="attribute",
                label="属性",
                type="select",
                default="none",
                options=[
                    {"label": "未选择", "value": "none"},
                ],
                help_text="可选。目前后台仅展示「未选择」，后续可扩展。",
            ),
            CredentialField(
                key="column_name",
                label="关联栏目",
                type="text",
                placeholder="栏目名称（可选）",
                help_text="可选。尝试在「关联栏目」弹窗中按名称选择。",
            ),
            CredentialField(
                key="login_required",
                label="必须登录才能查看全文",
                type="switch",
                default=False,
                help_text="可选。需粉丝数 100 以上才可勾选。",
            ),
            CredentialField(
                key="info_source",
                label="信息来源",
                type="select",
                default="none",
                options=[
                    {"label": "无特别声明", "value": "none"},
                    {"label": "引用声明", "value": "quote"},
                    {"label": "包含AI创作内容", "value": "ai"},
                    {"label": "包含虚构创作", "value": "fiction"},
                ],
                help_text="与后台「信息来源」一致。",
            ),
        ]

    def validate(self, ctx: PublishContext) -> list[str]:
        missing = super().validate(ctx)
        summary = str(ctx.option("summary") or "").strip()
        if len(summary) > 120:
            missing.append("摘要不能超过 120 字")
        return missing

    async def detect_login(self, context: BrowserContext, page: Page) -> bool:
        if await self.cookie_value(context, "ppinf") or await self.cookie_value(
            context, "ppmdig"
        ):
            return True
        if "mp.sohu.com/mpfe/v4/login" in (page.url or ""):
            return False
        return await url_looks_logged_in(page) and "mp.sohu.com" in page.url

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
            if _sohu_cdn(value):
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
                    ext = mime.split("/")[-1]
                return data, f"remote.{ext}", mime
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[搜狐号] 下载图片失败 {value[:80]}：{exc}")
                return None
        return None

    async def _resolve_account_id(self, page: Page) -> str:
        account_id = await page.evaluate(
            """() => {
                for (const entry of performance.getEntriesByType('resource')) {
                    const matched = String(entry.name).match(/accountId=(\\d+)/);
                    if (matched) return matched[1];
                }
                const matched = location.href.match(/accountId=(\\d+)/);
                return matched ? matched[1] : '';
            }"""
        )
        return str(account_id or "").strip()

    async def _upload_image_bytes(
        self,
        context: BrowserContext,
        data: bytes,
        filename: str,
        mime: str,
        *,
        account_id: str,
        referer: str = EDITOR_URL,
    ) -> str:
        if not account_id:
            raise PlatformApiError("缺少搜狐 accountId，无法上传图片")
        resp = await context.request.post(
            f"{SOHU_UPLOAD_API}?accountId={account_id}",
            multipart={
                "file": {
                    "name": filename or "image.jpg",
                    "mimeType": mime or "image/jpeg",
                    "buffer": data,
                }
            },
            headers={"referer": referer},
            timeout=60_000,
        )
        text = await resp.text()
        if not resp.ok:
            raise PlatformApiError(f"搜狐图床上传失败 HTTP {resp.status}：{text[:200]}")
        body = json.loads(text) if text else {}
        url = _normalize_sohu_url(str(body.get("url") or ""))
        if not url:
            raise PlatformApiError(f"搜狐图床未返回 URL：{text[:200]}")
        return url

    async def _ensure_sohu_image_url(
        self,
        context: BrowserContext,
        src: str,
        *,
        account_id: str,
        cache: dict[str, str],
    ) -> str | None:
        value = (src or "").strip()
        if not value:
            return None
        if value in cache:
            return cache[value]
        if _sohu_cdn(value):
            url = _normalize_sohu_url(value)
            cache[value] = url
            return url
        loaded = await self._load_image_bytes(context, value)
        if loaded is None:
            return None
        data, filename, mime = loaded
        url = await self._upload_image_bytes(
            context, data, filename, mime, account_id=account_id
        )
        cache[value] = url
        logger.info(f"[搜狐号] 图片已上传图床：{value[:60]} -> {url}")
        return url

    async def _rewrite_content_images(
        self,
        context: BrowserContext,
        html: str,
        result: PublishResult,
        *,
        account_id: str,
    ) -> str:
        rewritten = html or ""
        srcs = _IMG_SRC_RE.findall(rewritten)
        if not srcs:
            return rewritten
        cache: dict[str, str] = {}
        ok = fail = 0
        for src in dict.fromkeys(srcs):
            try:
                sohu_url = await self._ensure_sohu_image_url(
                    context, src, account_id=account_id, cache=cache
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[搜狐号] 正文图上传失败 {src[:80]}：{exc}")
                sohu_url = None
            if not sohu_url:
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
            for quote in ('"', "'"):
                rewritten = rewritten.replace(
                    f"src={quote}{src}{quote}", f"src={quote}{sohu_url}{quote}"
                )
        result.log(f"正文图片：上传 {ok} 张，移除/跳过 {fail} 张")
        return rewritten

    async def _resolve_cover_local_path(
        self,
        context: BrowserContext,
        cover: str,
        result: PublishResult,
    ) -> Path | None:
        local = local_upload_path(cover)
        if local is not None:
            return local
        if cover.startswith(("http://", "https://")):
            try:
                resp = await context.request.get(cover, timeout=60_000)
                if not resp.ok:
                    result.log(f"封面下载失败 HTTP {resp.status}", level="warning")
                    return None
                data = await resp.body()
                ext, _ = _sniff_image(data)
                path = (
                    Path(__file__).resolve().parents[2]
                    / "data"
                    / "uploads"
                    / f"_sohu_cover_{abs(hash(cover)) % 10**8}.{ext}"
                )
                path.write_bytes(data)
                return path
            except Exception as exc:  # noqa: BLE001
                result.log(f"封面下载异常：{exc}", level="warning")
        return None

    async def _paste_quill_html(self, page: Page, html: str) -> bool:
        editor = page.locator("#editor .ql-editor, .ql-editor").first
        if not await editor.count():
            return False
        await editor.click(timeout=8_000)
        await page.wait_for_timeout(300)
        try:
            result = await asyncio.wait_for(
                page.evaluate(
                    """(html) => {
                        const el = document.querySelector('#editor .ql-editor, .ql-editor');
                        if (!el) return { ok: false, len: 0 };
                        el.focus();
                        el.innerHTML = html;
                        el.dispatchEvent(new Event('input', { bubbles: true }));
                        const len = (el.innerText || '').trim().length;
                        return { ok: len > 0, len };
                    }""",
                    html,
                ),
                timeout=25,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[搜狐号] Quill 写入超时或失败：{exc}")
            return False
        if not result.get("ok"):
            return False
        logger.info(f"[搜狐号] 正文已写入 Quill，约 {result.get('len', 0)} 字")
        return True

    async def _editor_text_length(self, page: Page) -> int:
        try:
            return int(
                await page.evaluate(
                    "() => (document.querySelector('#editor .ql-editor, .ql-editor')?.innerText || '').trim().length"
                )
            )
        except Exception:  # noqa: BLE001
            return 0

    async def _editor_image_count(self, page: Page) -> int:
        try:
            return int(
                await page.evaluate(
                    "() => document.querySelector('#editor .ql-editor, .ql-editor')?.querySelectorAll('img').length || 0"
                )
            )
        except Exception:  # noqa: BLE001
            return 0

    async def _fill_summary(
        self, page: Page, summary: str, result: PublishResult
    ) -> None:
        text = (summary or "").strip()[:120]
        if not text:
            return
        loc = page.locator("textarea.abstract-main-textarea").first
        if not await loc.count():
            result.log("未找到摘要输入框，已跳过", level="warning")
            return
        await loc.fill(text, timeout=8_000)
        result.log(f"已填写摘要（{len(text)} 字）")

    async def _upload_cover(
        self,
        ctx: PublishContext,
        context: BrowserContext,
        page: Page,
        result: PublishResult,
        *,
        account_id: str,
    ) -> None:
        cover = resolve_cover(ctx)
        if not cover:
            return
        local_path = await self._resolve_cover_local_path(context, cover, result)
        if local_path is None:
            result.log(f"封面不可读，已跳过：{cover[:120]}", level="warning")
            return
        try:
            upload_box = page.locator(".upload-file.mp-upload").first
            await upload_box.scroll_into_view_if_needed(timeout=5_000)
            await upload_box.click(timeout=5_000)
            await page.wait_for_timeout(800)
            file_input = page.locator("input[type=file]").last
            if not await file_input.count():
                result.log("未找到封面上传控件，已跳过", level="warning")
                return
            await file_input.set_input_files(str(local_path), timeout=15_000)
            await page.wait_for_timeout(4000)
            preview = await page.evaluate(
                """() => {
                    const img = document.querySelector('.upload-file img, .upload-control img');
                    return img?.src || '';
                }"""
            )
            if preview and not preview.startswith("data:"):
                result.log(f"封面已上传：{preview[:80]}")
            else:
                # 页面上传控件偶发不刷新预览，但图床接口可用
                url = await self._ensure_sohu_image_url(
                    context, cover, account_id=account_id, cache={}
                )
                if url:
                    result.log(f"封面已上传图床：{url[:80]}")
        except Exception as exc:  # noqa: BLE001
            result.log(f"封面上传失败（可手动补）：{exc}", level="warning")

    async def _select_topic(
        self, page: Page, keyword: str, result: PublishResult
    ) -> None:
        kw = (keyword or "").strip()
        if not kw:
            return
        try:
            topic_section = page.locator(".option-item").filter(has_text="话题").first
            select = topic_section.locator(".el-select").first
            if not await select.count():
                select = page.locator(".el-select").first
            await select.click(timeout=5_000)
            await page.wait_for_timeout(500)
            search = page.locator(
                ".el-select-dropdown input.el-select__input, .el-select-dropdown .el-input__inner"
            ).last
            if await search.count():
                await search.fill(kw, timeout=5_000)
            else:
                await page.keyboard.type(kw)
            await page.wait_for_timeout(1500)
            item = page.locator(".el-select-dropdown__item:visible").filter(
                has_text=kw
            ).first
            if not await item.count():
                item = page.locator(".el-select-dropdown__item:visible").first
            if await item.count():
                await item.click(timeout=5_000)
                result.log(f"已选择话题：{kw}")
            else:
                result.log(f"未匹配到话题「{kw}」，已跳过", level="warning")
            await page.keyboard.press("Escape")
        except Exception as exc:  # noqa: BLE001
            result.log(f"设置话题失败：{exc}", level="warning")

    async def _select_info_source(
        self, page: Page, key: str, result: PublishResult
    ) -> None:
        label = _INFO_SOURCE_LABELS.get(str(key or "none").strip(), "无特别声明")
        try:
            radio = page.locator(".info-radio-label").filter(has_text=label).first
            if await radio.count():
                await radio.click(timeout=5_000)
                result.log(f"信息来源：{label}")
        except Exception as exc:  # noqa: BLE001
            result.log(f"设置信息来源失败：{exc}", level="warning")

    async def _set_login_required(self, page: Page, enabled: bool, result: PublishResult) -> None:
        if not enabled:
            return
        try:
            box = page.locator(".check-visible-box").first
            if not await box.count():
                result.log("未找到可见范围设置，已跳过", level="warning")
                return
            checkbox = box.locator(".el-checkbox, input[type=checkbox]").first
            if not await checkbox.is_visible(timeout=2_000):
                result.log("「必须登录查看全文」当前不可选（可能需粉丝数 100+）", level="warning")
                return
            await checkbox.click(timeout=5_000)
            result.log("已勾选：必须登录才能查看全文")
        except Exception as exc:  # noqa: BLE001
            result.log(f"设置可见范围失败：{exc}", level="warning")

    async def _bind_column(
        self, page: Page, column_name: str, result: PublishResult
    ) -> None:
        name = (column_name or "").strip()
        if not name:
            return
        try:
            btn = page.locator(".bind-column-btn").first
            if not await btn.count():
                result.log("未找到「关联栏目」按钮，已跳过", level="warning")
                return
            await btn.click(timeout=5_000)
            await page.wait_for_timeout(1000)
            dialog = page.locator(".el-dialog:visible").first
            search = dialog.locator("input").first
            if await search.count():
                await search.fill(name, timeout=5_000)
                await page.wait_for_timeout(1000)
            item = dialog.locator(".el-dialog__body *").filter(has_text=name).first
            if await item.count():
                await item.click(timeout=5_000)
                confirm = page.locator(
                    ".el-dialog:visible button:has-text('确定'), .el-dialog:visible button:has-text('确认')"
                ).first
                if await confirm.count():
                    await confirm.click(timeout=5_000)
                result.log(f"已关联栏目：{name}")
            else:
                await page.keyboard.press("Escape")
                result.log(f"未找到栏目「{name}」，已跳过", level="warning")
        except Exception as exc:  # noqa: BLE001
            result.log(f"关联栏目失败：{exc}", level="warning")

    async def _apply_publish_options(
        self,
        ctx: PublishContext,
        context: BrowserContext,
        page: Page,
        result: PublishResult,
        *,
        content_html: str,
        account_id: str,
    ) -> None:
        summary = str(ctx.option("summary") or "").strip()
        if not summary:
            summary = make_summary(content_html, 120)
        await self._fill_summary(page, summary, result)
        await self._upload_cover(ctx, context, page, result, account_id=account_id)
        await self._select_topic(page, str(ctx.option("topic") or ""), result)
        await self._bind_column(page, str(ctx.option("column_name") or ""), result)
        await self._set_login_required(page, bool(ctx.option("login_required")), result)
        await self._select_info_source(
            page, str(ctx.option("info_source") or "none"), result
        )

    async def publish_via_dom(
        self, ctx, context, page  # type: ignore[override]
    ) -> PublishResult:
        result = PublishResult(success=False)
        page.set_default_timeout(30_000)
        await page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(4000)

        if "addarticle" not in page.url:
            raise PlatformApiError(
                f"未进入搜狐号发文页（当前 {page.url}），请确认登录态有效"
            )

        account_id = await self._resolve_account_id(page)
        if not account_id:
            result.log("未解析到 accountId，正文图片上传可能失败", level="warning")

        title = str(ctx.payload.get("title") or ctx.title or "未命名文章")
        content = str(ctx.payload.get("content") or ctx.content or "")

        if not await fill_first_visible(page, self.title_selectors, title):
            raise PlatformApiError("找不到标题输入框，页面可能已改版")
        result.log(f"已填写标题：{title[:40]}")

        content = await self._rewrite_content_images(
            context, content, result, account_id=account_id
        )
        if not await self._paste_quill_html(page, content):
            raise PlatformApiError("正文写入失败，Quill 编辑器可能已改版")
        await page.wait_for_timeout(1500)

        body_len = await self._editor_text_length(page)
        if body_len < 20:
            raise PlatformApiError(
                f"正文未成功写入编辑器（检测到 {body_len} 字），请检查内容格式"
            )
        img_count = await self._editor_image_count(page)
        result.log(f"正文已写入，约 {body_len} 字，图片 {img_count} 张")

        await self._apply_publish_options(
            ctx, context, page, result, content_html=content, account_id=account_id
        )

        draft = ctx.as_draft()
        buttons = self.draft_button_selectors if draft else self.publish_button_selectors
        if not await click_first_visible(page, buttons):
            raise PlatformApiError("找不到存草稿/发布按钮")

        await page.wait_for_timeout(3000)
        for sel in (
            "button:has-text('确定')",
            "button:has-text('确认')",
            ".el-button--primary:has-text('确定')",
        ):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=1_000):
                    await loc.click(timeout=3_000)
                    await page.wait_for_timeout(1000)
                    break
            except Exception:  # noqa: BLE001
                continue

        result.success = True
        result.url = page.url
        result.message = f"搜狐号已{'存草稿' if draft else '提交'}（页面操作）"
        result.detail = {"mode": "dom", "draft": draft}
        result.log(f"mode={'draft' if draft else 'publish'} url={page.url}")
        logger.info(f"[搜狐号] DOM 投递完成 draft={draft} url={page.url}")
        return result
