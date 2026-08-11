"""今日头条号发布器：浏览器登录 + 内部接口 / 编辑页 DOM 投递。"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from playwright.async_api import BrowserContext, Page

from app.core.config import BACKEND_DIR
from app.core.logging import logger
from app.models.enums import PublishPlatform
from app.schemas.publish import CredentialField
from app.services.publish.base import PublishContext, PublishResult
from app.services.publish.browser import BrowserPublisher, PlatformApiError
from app.services.publish.dom_utils import click_first_visible, url_looks_logged_in
from app.services.publish.html import MEDIA_MP_PROFILE
from app.services.publish.link_fetch import append_public_link
from app.services.publish.media import local_upload_path, option_list, resolve_cover

EDITOR_URL = "https://mp.toutiao.com/profile_v4/graphic/publish"
ARTICLE_LIST_API = "https://mp.toutiao.com/mp/agw/article/list"
PUBLISH_API = "https://mp.toutiao.com/mp/agw/article/publish?source=mp&type=article"
UPLOAD_PICTURE_API = (
    "https://mp.toutiao.com/mp/agw/article_material/photo/upload_picture"
    "?type=ueditor&pgc_watermark=1&action=uploadimage&encode=utf-8"
)
_PUBLISHED_STATUS = 3

_IMG_SRC_RE = re.compile(
    r'<img\b[^>]*?\bsrc=["\']([^"\']+)["\']',
    flags=re.IGNORECASE,
)

_COVER_LAYOUT_LABEL = {
    "single": "单图",
    "three": "三图",
    "none": "无封面",
}

_AD_DELIVERY_LABEL = {
    "revenue": "投放广告赚收益",
    "none": "不投放广告",
}

_WORK_DECLARATION_LABEL = {
    "network": "取材网络",
    "internal": "引用站内",
    "opinion": "个人观点，仅供参考",
    "ai": "引用AI",
    "fiction": "虚构演绎，故事经历",
    "investment": "投资观点，仅供参考",
    "health": "健康医疗分享，仅供参考",
}


class ToutiaoPublisher(BrowserPublisher):
    platform = PublishPlatform.TOUTIAO
    name = "今日头条"
    implemented = True
    login_with_password = False
    max_title_length = 30
    supports_markdown = True
    supports_cover = True
    supports_tags = True
    notes = (
        "验证码登录（头条号后台）。标题限 30 字；"
        "展示封面、投放广告为必填；合集不可配置；其他发布选项可选。"
    )

    login_url = "https://mp.toutiao.com/auth/page/login/"
    home_url = "https://mp.toutiao.com/"
    editor_url = EDITOR_URL
    content_list_urls = ("https://mp.toutiao.com/profile_v4/manage/content/all",)
    published_link_patterns = (
        r"www\.toutiao\.com/article/\d+",
        r"www\.toutiao\.com/a\d+",
        r"www\.toutiao\.com/item/\d+",
        r"m\.toutiao\.com/is/\d+",
    )
    published_list_tab_selectors = (
        "text=已发布",
        "text=全部已发布",
        ".byte-tabs-tab:has-text('已发布')",
    )
    html_profile = MEDIA_MP_PROFILE

    title_selectors = (
        "textarea[placeholder*='标题']",
        "textarea",
        "input[placeholder*='标题']",
    )
    body_selectors = (
        ".ProseMirror",
        "div[contenteditable='true']",
    )
    draft_button_selectors = (
        "button:has-text('存草稿')",
        "button:has-text('保存草稿')",
        "button:has-text('存为草稿')",
        "text=存草稿",
    )
    publish_button_selectors = (
        "button:has-text('预览并发布')",
        "button:has-text('发布')",
        "button:has-text('发表')",
    )

    def option_fields(self) -> list[CredentialField]:
        return [
            self.publish_mode_field(),
            CredentialField(
                key="cover_layout",
                label="展示封面",
                type="select",
                default="single",
                required=True,
                options=[
                    {"label": "单图", "value": "single"},
                    {"label": "三图", "value": "three"},
                    {"label": "无封面", "value": "none"},
                ],
                help_text="与后台「展示封面」一致；单图/三图需上传封面图。",
            ),
            CredentialField(
                key="cover_image",
                label="封面图",
                type="image",
                help_text="单图/三图模式下必填。",
            ),
            CredentialField(
                key="ad_delivery",
                label="投放广告",
                type="select",
                default="revenue",
                required=True,
                options=[
                    {"label": "投放广告赚收益", "value": "revenue"},
                    {"label": "不投放广告", "value": "none"},
                ],
                help_text="与后台「投放广告」一致，必选。",
            ),
            CredentialField(
                key="location",
                label="添加位置",
                type="text",
                placeholder="标记城市，让更多同城用户看到（可选）",
                help_text="可选。留空则不设置位置。",
            ),
            CredentialField(
                key="first_release",
                label="声明首发",
                type="switch",
                default=False,
                help_text="可选。勾选「头条首发」。",
            ),
            CredentialField(
                key="sync_weitoutiao",
                label="同时发布微头条",
                type="switch",
                default=False,
                help_text="可选。勾选「发布得更多收益」。",
            ),
            CredentialField(
                key="work_declaration",
                label="作品声明",
                type="checkboxes",
                default=[],
                options=[
                    {"label": "取材网络", "value": "network"},
                    {"label": "引用站内", "value": "internal"},
                    {"label": "个人观点，仅供参考", "value": "opinion"},
                    {"label": "引用AI", "value": "ai"},
                    {"label": "虚构演绎，故事经历", "value": "fiction"},
                    {"label": "投资观点，仅供参考", "value": "investment"},
                    {"label": "健康医疗分享，仅供参考", "value": "health"},
                ],
                help_text="可选。可多选，也可都不选。",
            ),
        ]

    def validate(self, ctx: PublishContext) -> list[str]:
        missing = super().validate(ctx)
        layout = str(ctx.option("cover_layout", "single")).strip()
        if layout in {"single", "three"} and not resolve_cover(ctx):
            missing.append("单图/三图模式下封面图必填，请上传封面")
        if not str(ctx.option("ad_delivery", "")).strip():
            missing.append("请选择投放广告选项")
        return missing

    async def detect_login(self, context: BrowserContext, page: Page) -> bool:
        if await self.cookie_value(context, "sessionid") or await self.cookie_value(
            context, "sid_tt"
        ):
            return True
        return await url_looks_logged_in(
            page, deny_keywords=("login", "auth/page", "passport", "signin")
        ) and "mp.toutiao.com" in page.url

    # ---------------- 链接抓取 ----------------

    async def fetch_published_links(self, ctx: PublishContext) -> list[dict[str, str]]:
        """从头条号内容管理 API 抓取已发布文章（status=3）。"""
        from app.services.browser import has_profile

        key = self.profile_key(ctx.account_id)
        if not has_profile(key):
            return []

        collected: list[dict[str, str]] = []
        seen: set[str] = set()
        patterns = self.published_link_patterns

        async with self.session(ctx.account_id, headless=True) as (context, page):
            try:
                await page.goto(
                    self.content_list_urls[0],
                    wait_until="domcontentloaded",
                    timeout=60_000,
                )
                await page.wait_for_timeout(2000)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[{key}] 打开内容管理页失败，跳过链接抓取: {exc}")
                return []

            if not await self._safe_detect(context, page):
                logger.warning(f"[{key}] 登录态无效，跳过链接抓取")
                return []

            page_no = 1
            while page_no <= 100:
                try:
                    resp = await context.request.get(
                        ARTICLE_LIST_API,
                        params={
                            "status": "0",
                            "page": str(page_no),
                            "page_size": "50",
                        },
                        headers={"referer": self.content_list_urls[0]},
                        timeout=60_000,
                    )
                    if not resp.ok:
                        break
                    body = await resp.json()
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"[{key}] 抓取头条文章列表失败 page={page_no}: {exc}")
                    break

                articles = (body.get("data") or {}).get("articles") or []
                if not articles:
                    break

                for article in articles:
                    if not isinstance(article, dict):
                        continue
                    try:
                        status = int(article.get("status"))
                    except (TypeError, ValueError):
                        continue
                    if status != _PUBLISHED_STATUS:
                        continue
                    url = str(article.get("article_url") or "").strip()
                    if "preview_article" in url:
                        continue
                    append_public_link(
                        collected,
                        seen,
                        url=url,
                        title=str(article.get("title") or ""),
                        patterns=patterns,
                    )

                if len(articles) < 50:
                    break
                page_no += 1

        logger.info(f"[{key}] 抓取已发链接 {len(collected)} 条（内容管理-已发布）")
        return collected

    # ---------------- 投递辅助 ----------------

    async def _load_image_bytes(
        self, context: BrowserContext, src: str
    ) -> tuple[bytes, str, str] | None:
        value = (src or "").strip()
        if not value or value.startswith("data:"):
            return None

        if value.startswith(("http://", "https://")):
            parsed = urlparse(value)
            if parsed.path.startswith("/uploads/"):
                value = parsed.path

        local = local_upload_path(value)
        if local and local.is_file():
            data = local.read_bytes()
            mime = mimetypes.guess_type(local.name)[0] or "image/jpeg"
            return data, local.name, mime

        name = value.rsplit("/", 1)[-1]
        local2 = local_upload_path(f"/uploads/{name}")
        if local2 and local2.is_file():
            data = local2.read_bytes()
            mime = mimetypes.guess_type(local2.name)[0] or "image/jpeg"
            return data, local2.name, mime

        if value.startswith(("http://", "https://")):
            if "toutiaoimg.com" in value or "toutiao.com" in value:
                return None
            try:
                resp = await context.request.get(value, timeout=60_000)
                if resp.ok:
                    data = await resp.body()
                    ext = "jpg"
                    if data.startswith(b"\x89PNG"):
                        ext = "png"
                    mime = resp.headers.get("content-type", "").split(";")[0].strip()
                    if not mime.startswith("image/"):
                        mime = mimetypes.guess_type(f"x.{ext}")[0] or "image/jpeg"
                    return data, f"image.{ext}", mime
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[今日头条] 下载图片失败 {value[:120]}：{exc}")
        return None

    async def _resolve_cover_bytes(
        self, context: BrowserContext, cover: str, result: PublishResult
    ) -> tuple[bytes, str, str] | None:
        loaded = await self._load_image_bytes(context, cover)
        if loaded:
            return loaded
        result.log(f"封面不可读：{cover[:120]}", level="warning")
        return None

    async def _ensure_toutiao_image(
        self,
        context: BrowserContext,
        src: str,
        *,
        cache: dict[str, dict[str, Any]],
        result: PublishResult,
    ) -> dict[str, Any] | None:
        value = (src or "").strip()
        if not value:
            return None
        if value in cache:
            return cache[value]
        if "toutiaoimg.com" in value or (
            value.startswith(("http://", "https://")) and "toutiao.com" in value
        ):
            entry = {"url": value, "origin_web_uri": "", "web_uri": ""}
            cache[value] = entry
            return entry

        loaded = await self._load_image_bytes(context, value)
        if loaded is None:
            return None
        data, filename, mime = loaded
        upload = await self._upload_picture(context, data, filename, mime, result)
        if not upload:
            return None
        entry = {
            "url": upload.get("url") or upload.get("web_url") or "",
            "origin_web_uri": upload.get("origin_web_uri") or upload.get("web_uri") or "",
            "web_uri": upload.get("web_uri") or upload.get("origin_web_uri") or "",
        }
        cache[value] = entry
        return entry

    async def _rewrite_content_images(
        self,
        context: BrowserContext,
        html: str,
        result: PublishResult,
    ) -> str:
        rewritten = html or ""
        srcs = _IMG_SRC_RE.findall(rewritten)
        if not srcs:
            return rewritten

        cache: dict[str, dict[str, Any]] = {}
        ok = fail = 0
        for src in dict.fromkeys(srcs):
            try:
                entry = await self._ensure_toutiao_image(
                    context, src, cache=cache, result=result
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[今日头条] 正文图上传失败 {src[:80]}：{exc}")
                entry = None
            if not entry or not entry.get("url"):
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
            url = entry["url"]
            uri = entry.get("origin_web_uri") or entry.get("web_uri") or ""
            for quote in ('"', "'"):
                old = f"src={quote}{src}{quote}"
                new = f'src={quote}{url}{quote}'
                if uri:
                    new += f' web_uri={quote}{uri}{quote}'
                rewritten = rewritten.replace(old, new)
        result.log(f"正文图片：上传 {ok} 张，移除/跳过 {fail} 张")
        return rewritten

    def _parse_publish_response(self, body: dict[str, Any]) -> dict[str, Any]:
        code = body.get("code")
        err_no = body.get("err_no")
        if code not in (0, None) and err_no not in (0, None):
            raise PlatformApiError(
                f"发文接口返回错误：{body.get('message') or body.get('reason') or body}"
            )
        data = body.get("data")
        if not isinstance(data, dict):
            raise PlatformApiError(
                f"发文接口返回失败：{body.get('message') or body.get('reason') or body}"
            )
        pgc_id = str(data.get("pgc_id") or data.get("id") or "").strip()
        if not pgc_id or pgc_id == "0":
            raise PlatformApiError(
                f"发文未生成有效稿件：{body.get('message') or body.get('reason') or 'pgc_id=0'}"
            )
        return data

    async def _upload_picture(
        self,
        context: BrowserContext,
        image_bytes: bytes,
        filename: str,
        mime: str,
        result: PublishResult,
    ) -> dict[str, Any] | None:
        resp = await context.request.post(
            UPLOAD_PICTURE_API,
            multipart={
                "upfile": {
                    "name": filename,
                    "mimeType": mime,
                    "buffer": image_bytes,
                }
            },
            headers={"referer": EDITOR_URL},
            timeout=120_000,
        )
        if not resp.ok:
            result.log(f"封面上传 HTTP {resp.status}", level="warning")
            return None
        try:
            body = await resp.json()
        except Exception:  # noqa: BLE001
            result.log("封面上传响应不是 JSON", level="warning")
            return None
        if body.get("state") != "SUCCESS":
            result.log(f"封面上传失败：{body.get('message') or body}", level="warning")
            return None
        return body

    def _build_pgc_feed_covers(self, upload: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": 0,
            "url": upload.get("url") or upload.get("web_url") or "",
            "uri": upload.get("origin_web_uri") or upload.get("web_uri") or "",
            "origin_uri": upload.get("origin_web_uri") or upload.get("web_uri") or "",
            "ic_uri": "",
            "thumb_width": int(upload.get("width") or 0),
            "thumb_height": int(upload.get("height") or 0),
        }

    def _article_ad_type(self, ctx: PublishContext) -> int:
        return 2 if str(ctx.option("ad_delivery", "revenue")) == "revenue" else 0

    async def _build_feed_covers(
        self, ctx: PublishContext, context: BrowserContext, result: PublishResult
    ) -> list[dict[str, Any]]:
        layout = str(ctx.option("cover_layout", "single")).strip()
        if layout == "none":
            return []

        cover = resolve_cover(ctx)
        if not cover:
            raise PlatformApiError("单图/三图模式需要封面图")

        resolved = await self._resolve_cover_bytes(context, cover, result)
        if not resolved:
            raise PlatformApiError("封面图不可读或下载失败")

        image_bytes, filename, mime = resolved
        upload = await self._upload_picture(context, image_bytes, filename, mime, result)
        if not upload:
            raise PlatformApiError("封面上传失败")

        entry = self._build_pgc_feed_covers(upload)
        count = 3 if layout == "three" else 1
        return [entry.copy() for _ in range(count)]

    async def _find_article_url(
        self,
        context: BrowserContext,
        *,
        title: str,
        pgc_id: str = "",
    ) -> str:
        try:
            resp = await context.request.get(
                ARTICLE_LIST_API,
                params={"status": "0", "page": "1", "page_size": "20"},
                headers={"referer": self.content_list_urls[0]},
                timeout=60_000,
            )
            if not resp.ok:
                return ""
            body = await resp.json()
        except Exception:  # noqa: BLE001
            return ""

        articles = (body.get("data") or {}).get("articles") or []
        for article in articles:
            if not isinstance(article, dict):
                continue
            aid = str(article.get("pgc_id") or article.get("id") or "")
            if pgc_id and aid == pgc_id:
                return str(article.get("article_url") or "").strip()
            if title and str(article.get("title") or "").strip() == title.strip():
                url = str(article.get("article_url") or "").strip()
                if url and "preview_article" not in url:
                    return url
        return ""

    async def _editor_text_length(self, page: Page) -> int:
        try:
            return int(
                await page.evaluate(
                    "() => (document.querySelector('.ProseMirror')?.innerText || '').trim().length"
                )
            )
        except Exception:  # noqa: BLE001
            return 0

    async def _paste_prosemirror_html(self, page: Page, html: str) -> bool:
        editor = page.locator(".ProseMirror").first
        if not await editor.count():
            return False
        await editor.click(timeout=8_000)
        await page.wait_for_timeout(300)
        ok = await page.evaluate(
            """(html) => {
                const editor = document.querySelector('.ProseMirror');
                if (!editor) return false;
                editor.focus();
                try {
                    document.execCommand('selectAll', false);
                } catch (e) {}
                if (document.execCommand('insertHTML', false, html)) {
                    return true;
                }
                const dt = new DataTransfer();
                dt.setData('text/html', html);
                editor.dispatchEvent(new ClipboardEvent('paste', {
                    bubbles: true, cancelable: true, clipboardData: dt,
                }));
                return (editor.innerText || '').trim().length > 0;
            }""",
            html,
        )
        return bool(ok)

    async def _click_text_option(
        self, page: Page, text: str, *, scope: str = ""
    ) -> bool:
        try:
            root = page.locator(scope).first if scope else page.locator("body")
            target = root.locator("label, span, div").filter(has_text=text).last
            if await target.is_visible(timeout=2_000):
                await target.click(timeout=5_000)
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    async def _apply_publish_sidebar(
        self,
        ctx: PublishContext,
        context: BrowserContext,
        page: Page,
        result: PublishResult,
    ) -> None:
        layout = str(ctx.option("cover_layout", "single")).strip()
        layout_label = _COVER_LAYOUT_LABEL.get(layout, "单图")
        if await self._click_text_option(page, layout_label):
            result.log(f"展示封面：{layout_label}")
            await page.wait_for_timeout(400)

        if layout in {"single", "three"}:
            cover = resolve_cover(ctx)
            resolved = await self._resolve_cover_bytes(context, cover, result)
            if resolved:
                image_bytes, filename, _ = resolved
                tmp = (
                    BACKEND_DIR
                    / "data"
                    / "uploads"
                    / f"_toutiao_cover_{hashlib.md5(image_bytes).hexdigest()[:10]}{Path(filename).suffix or '.jpg'}"
                )
                tmp.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_bytes(image_bytes)
                try:
                    add_btn = page.locator("div.article-cover-add").first
                    if await add_btn.is_visible(timeout=2_000):
                        await add_btn.click(timeout=5_000)
                    else:
                        await page.locator("div, span").filter(
                            has_text="添加封面"
                        ).last.click(timeout=5_000)
                    await page.wait_for_timeout(800)
                    upload_tab = page.locator("div.btn-upload-handle.upload-handler").first
                    if await upload_tab.is_visible(timeout=2_000):
                        await upload_tab.click(timeout=5_000)
                    else:
                        await page.locator("div, span").filter(
                            has_text="本地上传"
                        ).last.click(timeout=5_000)
                    await page.wait_for_timeout(500)
                    file_input = page.locator("input[type='file']").first
                    await file_input.set_input_files(str(tmp), timeout=15_000)
                    confirm = page.locator("button[data-e2e='imageUploadConfirm-btn']").first
                    try:
                        await confirm.wait_for(state="visible", timeout=30_000)
                        await page.wait_for_timeout(1500)
                        await confirm.click(timeout=8_000)
                    except Exception:  # noqa: BLE001
                        await click_first_visible(
                            page,
                            (
                                "button:has-text('确定')",
                                "button:has-text('确认')",
                            ),
                        )
                    await page.wait_for_timeout(1500)
                    result.log("封面图已上传")
                    if layout == "three":
                        result.log("三图模式暂使用同一张封面，可在后台手动调整", level="warning")
                except Exception as exc:  # noqa: BLE001
                    raise PlatformApiError(f"封面上传失败：{exc}") from exc
            else:
                raise PlatformApiError("封面图不可读")

        ad_label = _AD_DELIVERY_LABEL.get(
            str(ctx.option("ad_delivery", "revenue")), "投放广告赚收益"
        )
        if await self._click_text_option(page, ad_label):
            result.log(f"投放广告：{ad_label}")

        location = str(ctx.option("location") or "").strip()
        if location:
            try:
                loc_input = page.locator(
                    "input[placeholder*='城市'], input[placeholder*='位置']"
                ).first
                if await loc_input.is_visible(timeout=2_000):
                    await loc_input.fill(location, timeout=5_000)
                    await page.wait_for_timeout(800)
                    option = page.locator(f"[role='option']:has-text('{location}')").first
                    if await option.is_visible(timeout=2_000):
                        await option.click(timeout=5_000)
                    result.log(f"添加位置：{location}")
            except Exception as exc:  # noqa: BLE001
                result.log(f"设置位置失败（可忽略）：{exc}", level="warning")

        if ctx.option("first_release"):
            if await self._click_text_option(page, "头条首发"):
                result.log("已勾选头条首发")

        sync_wt = ctx.option("sync_weitoutiao")
        if sync_wt is True:
            for text in ("同时发布微头条", "发布得更多收益"):
                if await self._click_text_option(page, text):
                    result.log(f"已勾选：{text}")
                    break
        elif sync_wt is False:
            for text in ("同时发布微头条", "发布得更多收益"):
                try:
                    box = page.locator("label").filter(has_text=text).locator("input[type='checkbox']").first
                    if await box.is_visible(timeout=1_000) and await box.is_checked():
                        await box.click(timeout=3_000)
                        result.log(f"已取消：{text}")
                        break
                except Exception:  # noqa: BLE001
                    continue

        for key in option_list(ctx, "work_declaration"):
            label = _WORK_DECLARATION_LABEL.get(key, "")
            if label and await self._click_text_option(page, label):
                result.log(f"作品声明：{label}")

    async def _submit_via_dom(
        self, page: Page, *, draft: bool, result: PublishResult
    ) -> None:
        if draft:
            if not await click_first_visible(page, self.draft_button_selectors):
                raise PlatformApiError("找不到存草稿按钮")
            await page.wait_for_timeout(3000)
            return

        preview = page.locator("button").filter(has_text="预览并发布").last
        if await preview.is_visible(timeout=3_000) and await preview.is_enabled():
            await preview.click(timeout=10_000)
        elif not await click_first_visible(page, self.publish_button_selectors):
            raise PlatformApiError("找不到发布按钮")

        await page.wait_for_timeout(3000)
        final = page.locator(".publish-btn-last").first
        if await final.is_visible(timeout=5_000):
            await final.click(timeout=10_000)
        else:
            await click_first_visible(
                page,
                (
                    ".byte-modal .byte-btn-primary:has-text('确认发布')",
                    ".byte-modal .byte-btn-primary:has-text('确定')",
                    "button:has-text('确认发布')",
                ),
            )
        await page.wait_for_timeout(4000)

    # ---------------- 投递 ----------------

    async def publish_via_api(
        self, ctx: PublishContext, context: BrowserContext, page: Page
    ) -> PublishResult:
        result = PublishResult(success=False)
        await page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(2000)

        title = str(ctx.payload.get("title") or ctx.title or "未命名文章")
        content = str(ctx.payload.get("content") or ctx.content or "")
        if not content.strip():
            raise PlatformApiError("正文为空")
        content = await self._rewrite_content_images(context, content, result)

        covers = await self._build_feed_covers(ctx, context, result)
        draft = ctx.as_draft()
        form: dict[str, str] = {
            "title": title,
            "content": content,
            "article_ad_type": str(self._article_ad_type(ctx)),
            "article_type": "0",
            "from_diagnosis": "0",
            "origin_debut_check_pgc_normal": "1" if ctx.option("first_release") else "0",
            "tree_plan_article": "0",
            "save": "1" if draft else "0",
            "pgc_id": "0",
            "pgc_feed_covers": json.dumps(covers, ensure_ascii=False),
        }
        result.log(
            f"封面={len(covers)}张 广告={'投放' if self._article_ad_type(ctx) == 2 else '不投放'}"
        )

        resp = await context.request.post(
            PUBLISH_API,
            form=form,
            headers={"referer": EDITOR_URL, "origin": "https://mp.toutiao.com"},
            timeout=120_000,
        )
        if not resp.ok:
            raise PlatformApiError(f"发文接口 HTTP {resp.status}")

        body = await resp.json()
        data = self._parse_publish_response(body)

        pgc_id = str(data.get("pgc_id") or data.get("id") or "")
        article_url = str(data.get("article_url") or data.get("url") or "").strip()
        if not article_url:
            article_url = await self._find_article_url(
                context, title=title, pgc_id=pgc_id
            )

        result.success = True
        result.detail = {"mode": "api", "draft": draft, "pgc_id": pgc_id}
        if draft:
            result.url = (
                f"{EDITOR_URL}?pgc_id={pgc_id}" if pgc_id else EDITOR_URL
            )
            result.message = "已存为今日头条草稿（接口）"
        else:
            result.url = article_url or (
                f"{EDITOR_URL}?pgc_id={pgc_id}" if pgc_id else EDITOR_URL
            )
            result.message = "已提交到今日头条（接口）"
        result.log(f"pgc_id={pgc_id or '未知'} url={result.url}")
        return result

    async def publish_via_dom(
        self, ctx: PublishContext, context: BrowserContext, page: Page
    ) -> PublishResult:
        result = PublishResult(success=False)
        await page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(2500)

        title = str(ctx.payload.get("title") or ctx.title or "未命名文章")
        content = str(ctx.payload.get("content") or ctx.content or "")
        content = await self._rewrite_content_images(context, content, result)

        from app.services.publish.dom_utils import fill_first_visible

        if not await fill_first_visible(page, self.title_selectors, title):
            raise PlatformApiError("找不到标题输入框，页面可能已改版")
        result.log(f"已填写标题：{title[:40]}")

        if not await self._paste_prosemirror_html(page, content):
            raise PlatformApiError("正文写入失败，编辑器可能已改版")
        await page.wait_for_timeout(2000)

        body_len = await self._editor_text_length(page)
        if body_len < 20:
            raise PlatformApiError(
                f"正文未成功写入编辑器（检测到 {body_len} 字），请检查内容格式"
            )
        result.log(f"正文已写入，约 {body_len} 字")

        await self._apply_publish_sidebar(ctx, context, page, result)

        draft = ctx.as_draft()
        await self._submit_via_dom(page, draft=draft, result=result)

        pgc_id = ""
        if "pgc_id=" in page.url:
            pgc_id = page.url.split("pgc_id=")[-1].split("&")[0]

        article_url = ""
        if not draft:
            article_url = await self._find_article_url(
                context, title=title, pgc_id=pgc_id
            )

        result.success = True
        result.detail = {"mode": "dom", "draft": draft, "pgc_id": pgc_id}
        if draft:
            result.url = page.url if "pgc_id=" in page.url else EDITOR_URL
            result.message = "已存为今日头条草稿（页面操作）"
        else:
            result.url = article_url or page.url
            if not article_url:
                result.log("未获取到公开文章链接，请到内容管理确认", level="warning")
            result.message = "已提交到今日头条（页面操作）"
        result.log(f"mode={'draft' if draft else 'publish'} url={result.url}")
        logger.info(f"[今日头条] DOM 投递完成 draft={draft} url={result.url}")
        return result
