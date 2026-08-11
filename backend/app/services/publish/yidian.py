"""一点号（一点资讯）发布器：浏览器登录 + 编辑页 DOM 投递。"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from playwright.async_api import BrowserContext, Page

from app.core.logging import logger
from app.models.enums import PublishPlatform
from app.schemas.publish import CredentialField
from app.services.publish.base import PublishContext, PublishResult
from app.services.publish.browser import BrowserPublisher, PlatformApiError
from app.services.publish.dom_utils import click_first_visible, paste_html
from app.services.publish.html import MEDIA_MP_PROFILE
from app.services.publish.link_fetch import append_public_link
from app.services.publish.media import local_upload_path, resolve_cover

_AUTH_COOKIE_NAMES = {
    "JSESSIONID",
    "yidian_uid",
    "userid",
    "userId",
    "UID",
    "token",
    "mp_token",
    "username",
}

EDITOR_URL = "https://mp.yidianzixun.com/#/Writing/articleEditor"
HOME_URL = "https://mp.yidianzixun.com/#/Home"
PUBLISH_LIST_URL = "https://mp.yidianzixun.com/#/ArticleManual/original/publish"
ARTICLE_LIST_API = "https://mp.yidianzixun.com/model/Article"
UPLOAD_URL = "https://mp.yidianzixun.com/upload?action=uploadimage&picType=wemedia_cnt"
GET_IMAGE_URL = "https://mp.yidianzixun.com/api/getImageFromUrl"
_PUBLISHED_STATUSES = {2, 6, 7}

_IMG_SRC_RE = re.compile(
    r'<img\b[^>]*?\bsrc=["\']([^"\']+)["\']',
    flags=re.IGNORECASE,
)

_COVER_LAYOUT_LABEL = {
    "single": "单图",
    "three": "三图",
    "default": "默认",
}

_CONTENT_DECLARATION_LABEL = {
    "none": "无需声明",
    "self_shot": "内容自行拍摄",
    "network": "内容取材网络",
    "ai": "内容由AI生成",
    "fiction": "虚构情节内容",
    "marketing": "内容含营销信息",
    "opinion": "个人观点，仅供参考",
}


def _sniff_image(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if data.startswith(b"\x89PNG"):
        return "png", "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return "jpg", "image/jpeg"


def _is_yidian_cdn(url: str) -> bool:
    u = (url or "").lower()
    return "go2yd.com" in u or "yidianzixun.com" in u


class YidianPublisher(BrowserPublisher):
    platform = PublishPlatform.YIDIAN
    name = "一点号"
    implemented = True
    login_with_password = True
    max_title_length = 64
    supports_markdown = True
    supports_cover = True
    notes = (
        "支持账密登录。点「登录」后自动填表，滑块/验证码需手动完成。"
        "发文走「写文章」编辑器；正文配图会自动上传到一点图床。"
        "封面、内容声明、添加评论可在发布选项中配置（均可选）。"
    )

    login_url = "https://mp.yidianzixun.com/"
    home_url = HOME_URL
    editor_url = EDITOR_URL
    content_list_urls = (PUBLISH_LIST_URL,)
    published_link_patterns = (r"www\.yidianzixun\.com/article/\d+",)
    html_profile = MEDIA_MP_PROFILE

    password_tab_selectors = (
        "a:has-text('登录')",
        "button:has-text('登录')",
        "text=密码登录",
        "button:has-text('密码登录')",
    )

    title_selectors = (
        "input.post-title",
        "input.post-title.input",
        "input[placeholder*='标题']",
        "input[placeholder*='5-64']",
    )
    body_selectors = (
        "div.editor-content",
        "div.medium-editor-element",
        "div[contenteditable='true']",
    )
    draft_button_selectors = (
        "button.btn-save:has-text('存草稿')",
        "button:has-text('存草稿')",
        "text=存草稿",
    )
    publish_button_selectors = (
        "button.mp-btn-primary:has-text('发布')",
        "button:has-text('发布')",
        "text=发布",
    )

    def option_fields(self) -> list[CredentialField]:
        return [
            self.publish_mode_field(),
            CredentialField(
                key="cover_layout",
                label="封面类型",
                type="select",
                default="single",
                options=[
                    {"label": "单图", "value": "single"},
                    {"label": "三图（仅在 WiFi 下显示）", "value": "three"},
                    {"label": "默认", "value": "default"},
                ],
                help_text="与编辑器底部「封面」一致；留空封面图时「默认」可不设封面。",
            ),
            CredentialField(
                key="cover_image",
                label="封面图",
                type="image",
                help_text="可选。配合「单图」使用；三图模式暂仅支持上传主封面。",
            ),
            CredentialField(
                key="content_declaration",
                label="内容声明",
                type="select",
                default="none",
                options=[
                    {"label": "无需声明", "value": "none"},
                    {"label": "内容自行拍摄", "value": "self_shot"},
                    {"label": "内容取材网络", "value": "network"},
                    {"label": "内容由 AI 生成", "value": "ai"},
                    {"label": "虚构情节内容", "value": "fiction"},
                    {"label": "内容含营销信息", "value": "marketing"},
                    {"label": "个人观点，仅供参考", "value": "opinion"},
                ],
                help_text="对应编辑器底部「内容声明」单选项。",
            ),
            CredentialField(
                key="add_comment",
                label="添加评论",
                type="switch",
                default=False,
                help_text="可选。勾选后在文末添加官方评论模板。",
            ),
        ]

    async def prepare_login_page(self, page: Page) -> None:
        for sel in (
            "a:has-text('登录')",
            "button:has-text('登录')",
            ".login-btn",
            "text=登录",
        ):
            try:
                btn = page.locator(sel).first
                if await btn.is_visible(timeout=2_000):
                    await btn.click(timeout=5_000)
                    await page.wait_for_timeout(1000)
                    break
            except Exception:  # noqa: BLE001
                continue
        await super().prepare_login_page(page)

    async def fetch_published_links(self, ctx: PublishContext) -> list[dict[str, str]]:
        """从内容管理「手动发布 / 已发布」列表抓取外链。"""
        from app.services.browser import has_profile

        key = self.profile_key(ctx.account_id)
        if not has_profile(key):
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

            try:
                await page.goto(
                    PUBLISH_LIST_URL,
                    wait_until="domcontentloaded",
                    timeout=60_000,
                )
                await page.wait_for_timeout(2000)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[{key}] 打开已发布列表页失败: {exc}")

            page_no = 1
            page_total = 1
            while page_no <= page_total:
                params = {
                    "action": "simply_query",
                    "page": str(page_no),
                    "page_size": "50",
                    "status": "2,6,7",
                    "has_data": "1",
                    "type": "original",
                    "article_type": "all",
                    "push_status": "",
                    "from_time": "",
                    "to_time": "",
                    "title": "",
                }
                try:
                    resp = await context.request.get(
                        ARTICLE_LIST_API,
                        params=params,
                        timeout=60_000,
                    )
                    if not resp.ok:
                        text = await resp.text()
                        logger.warning(
                            f"[{key}] 抓取文章列表失败 HTTP {resp.status}：{text[:200]}"
                        )
                        break
                    body = await resp.json()
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"[{key}] 抓取文章列表异常 page={page_no}: {exc}")
                    break

                if str(body.get("status") or "").lower() == "failed":
                    reason = str(body.get("reason") or body.get("message") or "未知错误")
                    logger.warning(f"[{key}] 抓取文章列表失败：{reason}")
                    break

                posts = body.get("posts") or []
                page_total = int(body.get("page_total") or page_no)
                for post in posts:
                    if not isinstance(post, dict):
                        continue
                    try:
                        status = int(post.get("status"))
                    except (TypeError, ValueError):
                        continue
                    if status not in _PUBLISHED_STATUSES:
                        continue
                    news_id = str(post.get("newsId") or post.get("news_id") or "").strip()
                    if not news_id:
                        continue
                    url = f"https://www.yidianzixun.com/article/{news_id}"
                    append_public_link(
                        collected,
                        seen,
                        url=url,
                        title=str(post.get("title") or ""),
                        patterns=(r"yidianzixun\.com/article/",),
                    )

                page_no += 1
                if page_no > 100:
                    break

        logger.info(f"[{key}] 抓取已发链接 {len(collected)} 条（内容管理-已发布）")
        return collected

    async def detect_login(self, context: BrowserContext, page: Page) -> bool:
        try:
            if await page.locator("text=让创作有趣一点").first.is_visible(timeout=1_500):
                return False
        except Exception:  # noqa: BLE001
            pass
        try:
            login_btn = page.locator("a:has-text('登录'), button:has-text('登录')").first
            register_btn = page.locator(
                "a:has-text('注册'), button:has-text('注册')"
            ).first
            if await login_btn.is_visible(timeout=800) and await register_btn.is_visible(
                timeout=800
            ):
                return False
        except Exception:  # noqa: BLE001
            pass

        cookies = await context.cookies()
        names = {str(c.get("name") or "") for c in cookies}
        if names & _AUTH_COOKIE_NAMES:
            return True

        for text in ("写文章", "内容管理", "图文管理", "数据中心", "账号设置", "创作中心"):
            try:
                if await page.locator(f"text={text}").first.is_visible(timeout=800):
                    return True
            except Exception:  # noqa: BLE001
                continue
        return False

    async def _load_image_bytes(
        self, context: BrowserContext, src: str
    ) -> tuple[bytes, str] | None:
        value = (src or "").strip()
        if not value:
            return None
        if value.startswith("data:image/"):
            try:
                header, encoded = value.split(",", 1)
                mime = header.split(";")[0].split(":", 1)[1] or "image/jpeg"
                return base64.b64decode(encoded), mime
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
            return data, mime

        if value.startswith(("http://", "https://")):
            if _is_yidian_cdn(value):
                return None
            try:
                resp = await context.request.get(value, timeout=60_000)
                if not resp.ok:
                    return None
                data = await resp.body()
                mime = resp.headers.get("content-type", "").split(";")[0].strip()
                if not mime or not mime.startswith("image/"):
                    mime = _sniff_image(data)[1]
                return data, mime
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[一点号] 下载图片失败 {value[:120]}：{exc}")
                return None

        name = value.rsplit("/", 1)[-1]
        local2 = local_upload_path(f"/uploads/{name}")
        if local2 is not None:
            data = local2.read_bytes()
            mime = mimetypes.guess_type(local2.name)[0] or _sniff_image(data)[1]
            return data, mime
        return None

    async def _upload_image_bytes(
        self, context: BrowserContext, data: bytes, mime: str, filename: str
    ) -> str:
        """POST /upload?action=uploadimage → getImageFromUrl → inner_addr。"""
        ext, sniffed = _sniff_image(data)
        mime = sniffed or mime or "image/jpeg"
        name = filename if "." in filename else f"image.{ext}"
        resp = await context.request.post(
            UPLOAD_URL,
            multipart={
                "upfile": {"name": name, "mimeType": mime, "buffer": data},
            },
            timeout=120_000,
        )
        text = await resp.text()
        if not resp.ok:
            raise PlatformApiError(f"图片上传失败 HTTP {resp.status}：{text[:200]}")
        try:
            body = json.loads(text) if text else {}
        except json.JSONDecodeError as exc:
            raise PlatformApiError(f"上传响应不是 JSON：{text[:200]}") from exc
        if body.get("status") != "success" or not body.get("url"):
            raise PlatformApiError(f"图片上传失败：{text[:200]}")
        outer = str(body["url"])
        gresp = await context.request.get(
            f"{GET_IMAGE_URL}?src={quote(outer, safe='')}",
            timeout=120_000,
        )
        gtext = await gresp.text()
        if not gresp.ok:
            raise PlatformApiError(f"getImageFromUrl 失败 HTTP {gresp.status}：{gtext[:200]}")
        gbody = json.loads(gtext) if gtext else {}
        inner = gbody.get("inner_addr") or outer
        if gbody.get("status") != "success":
            raise PlatformApiError(f"getImageFromUrl 失败：{gtext[:200]}")
        return str(inner)

    async def _ensure_yidian_image_url(
        self,
        context: BrowserContext,
        src: str,
        *,
        cache: dict[str, str],
    ) -> str | None:
        value = (src or "").strip()
        if not value:
            return None
        if value in cache:
            return cache[value]
        if _is_yidian_cdn(value):
            cache[value] = value
            return value
        loaded = await self._load_image_bytes(context, value)
        if loaded is None:
            logger.warning(f"[一点号] 无法读取图片，跳过：{value[:120]}")
            return None
        data, mime = loaded
        name = value.rsplit("/", 1)[-1] or "image.png"
        url = await self._upload_image_bytes(context, data, mime, name)
        cache[value] = url
        logger.info(f"[一点号] 图片已上传图床：{value[:60]} -> {url[:80]}")
        return url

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
        cache: dict[str, str] = {}
        ok = fail = 0
        for src in srcs:
            try:
                yd_url = await self._ensure_yidian_image_url(context, src, cache=cache)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[一点号] 正文图上传失败 {src[:80]}：{exc}")
                yd_url = None
            if not yd_url:
                fail += 1
                continue
            ok += 1
            rewritten = rewritten.replace(f'src="{src}"', f'src="{yd_url}"')
            rewritten = rewritten.replace(f"src='{src}'", f"src='{yd_url}'")
        result.log(f"正文图片处理：成功 {ok}，失败/跳过 {fail}")
        return rewritten

    async def _dismiss_overlays(self, page: Page) -> None:
        for sel in (
            "button:has-text('我知道了')",
            "text=我知道了",
            ".el-dialog__headerbtn",
            "button.el-dialog__headerbtn",
            ".el-message-box__headerbtn",
        ):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=800):
                    await loc.click(timeout=2_000)
                    await page.wait_for_timeout(400)
            except Exception:  # noqa: BLE001
                continue

    async def _resolve_cover_local_path(
        self,
        context: BrowserContext,
        cover: str,
        result: PublishResult,
    ) -> Path | None:
        from app.core.config import BACKEND_DIR

        local = local_upload_path(cover)
        if local is not None and local.is_file():
            return local

        if cover.startswith(("http://", "https://")):
            try:
                resp = await context.request.get(cover, timeout=60_000)
                if resp.ok:
                    data = await resp.body()
                    ext, _ = _sniff_image(data)
                    path = (
                        BACKEND_DIR
                        / "data"
                        / "uploads"
                        / f"_yidian_cover_{hashlib.md5(data).hexdigest()[:10]}.{ext}"
                    )
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                    return path
            except Exception as exc:  # noqa: BLE001
                result.log(f"封面下载失败：{exc}")
        return None

    async def _cover_selector_visible(self, page: Page) -> bool:
        try:
            loc = page.locator(".cover-selector").first
            return await loc.is_visible(timeout=800)
        except Exception:  # noqa: BLE001
            return False

    async def _ensure_cover_selector(
        self,
        context: BrowserContext,
        page: Page,
        local_path: Path,
        result: PublishResult,
    ) -> None:
        """封面选择区仅在正文/外部图列表非空时出现，必要时注入一张图激活。"""
        if await self._cover_selector_visible(page):
            return
        data = local_path.read_bytes()
        mime = mimetypes.guess_type(local_path.name)[0] or _sniff_image(data)[1]
        url = await self._upload_image_bytes(context, data, mime, local_path.name)
        await page.evaluate(
            """(imgUrl) => {
                const ed = document.querySelector('.editor-content');
                if (!ed) return;
                const p = document.createElement('p');
                const img = document.createElement('img');
                img.src = imgUrl;
                p.appendChild(img);
                ed.appendChild(p);
                ed.dispatchEvent(new Event('input', { bubbles: true }));
            }""",
            url,
        )
        await page.wait_for_timeout(1500)
        result.log("已注入预览图以激活封面选择区")

    async def _confirm_cover_crop(self, page: Page) -> None:
        save_btn = page.locator(
            ".mp-crop-container button.mp-btn:not(.mp-btn-cancel)"
        ).first
        try:
            if await save_btn.is_visible(timeout=2_500):
                await save_btn.click(timeout=3_000)
                await page.wait_for_timeout(1_500)
        except Exception:  # noqa: BLE001
            pass
        for sel in (
            "button:has-text('确定')",
            ".el-message-box__btns button:has-text('确定')",
            "button:has-text('确认')",
        ):
            try:
                btn = page.locator(sel).first
                if await btn.is_visible(timeout=1_000):
                    await btn.click(timeout=3_000)
                    await page.wait_for_timeout(800)
                    break
            except Exception:  # noqa: BLE001
                continue

    async def _set_cover_from_selector(
        self,
        page: Page,
        local_path: Path,
        result: PublishResult,
        *,
        prefer_last: bool = True,
    ) -> bool:
        """在封面选择区上传图片并点击「设为封面图」。"""
        selector = page.locator(".cover-selector")
        if not await selector.first.is_visible(timeout=3_000):
            result.log("封面选择区未出现，无法上传封面")
            return False

        try:
            await page.locator(".cover-setter .cover-item").first.click(timeout=5_000)
            await page.wait_for_timeout(400)
        except Exception as exc:  # noqa: BLE001
            result.log(f"激活封面位失败：{exc}")

        before = await page.locator(".cover-selector .pre-img-container").count()
        upload_input = page.locator(
            ".cover-selector .upload-img-container input[type=file]"
        ).first
        await upload_input.set_input_files(str(local_path))
        await page.wait_for_timeout(4_000)

        try:
            await page.wait_for_function(
                "(n) => document.querySelectorAll('.cover-selector .pre-img-container').length > n",
                before,
                timeout=15_000,
            )
        except Exception:  # noqa: BLE001
            result.log("封面上传后未出现预览缩略图")

        set_btns = page.locator(".cover-selector .pre-img-container .setting-btn")
        count = await set_btns.count()
        if count == 0:
            set_btns = page.locator(".cover-selector .setting-btn")
            count = await set_btns.count()
        if count == 0:
            result.log("未找到「设为封面图」按钮")
            return False

        target = set_btns.last if prefer_last else set_btns.first
        await target.click(timeout=5_000)
        await page.wait_for_timeout(1_000)
        await self._confirm_cover_crop(page)

        preview = page.locator(".cover-setter .cover-item img.preview").first
        src = ""
        if await preview.count():
            src = (await preview.get_attribute("src")) or ""
        if src and not src.startswith("data:"):
            result.log(f"封面已设置：{src[:80]}")
            return True
        result.log("封面可能未生效，请手动检查")
        return False

    async def _list_cover_selector_urls(self, page: Page) -> list[str]:
        try:
            return await page.evaluate(
                """() => {
                    const urls = [];
                    for (const item of document.querySelectorAll('.cover-selector .pre-img-container')) {
                        const pre = item.querySelector('.pre-img-item');
                        if (pre) {
                            const style = pre.getAttribute('style') || '';
                            const m = style.match(/url\\(['"]?([^'")\\s]+)/i);
                            if (m) urls.push(m[1]);
                        }
                        const img = item.querySelector('img');
                        if (img && img.src) urls.push(img.src);
                    }
                    return urls;
                }"""
            )
        except Exception:  # noqa: BLE001
            return []

    @staticmethod
    def _image_url_matches(left: str, right: str) -> bool:
        a = (left or "").strip()
        b = (right or "").strip()
        if not a or not b:
            return False
        if a in b or b in a:
            return True
        a_tail = a.rsplit("/", 1)[-1]
        b_tail = b.rsplit("/", 1)[-1]
        if a_tail and b_tail and (a_tail in b_tail or b_tail in a_tail):
            return True
        return False

    async def _set_cover_from_existing_image(
        self,
        page: Page,
        image_url: str,
        result: PublishResult,
    ) -> bool:
        """正文已有图时，直接点对应缩略图的「设为封面图」。"""
        if not await self._cover_selector_visible(page):
            return False

        urls = await self._list_cover_selector_urls(page)
        match_idx = next(
            (idx for idx, url in enumerate(urls) if self._image_url_matches(image_url, url)),
            -1,
        )
        if match_idx < 0:
            return False

        try:
            item = page.locator(".cover-selector .pre-img-container").nth(match_idx)
            await page.locator(".cover-setter .cover-item").first.click(timeout=5_000)
            await page.wait_for_timeout(300)
            await item.locator(".setting-btn").click(timeout=5_000)
            await page.wait_for_timeout(800)
            await self._confirm_cover_crop(page)
            preview = page.locator(".cover-setter .cover-item img.preview").first
            src = (await preview.get_attribute("src")) if await preview.count() else ""
            if src and not src.startswith("data:"):
                result.log("已使用正文图片设为封面")
                return True
        except Exception as exc:  # noqa: BLE001
            result.log(f"使用正文图设封面失败：{exc}")
        return False

    async def _upload_cover_image(
        self,
        ctx: PublishContext,
        context: BrowserContext,
        page: Page,
        result: PublishResult,
    ) -> None:
        cover = resolve_cover(ctx)
        layout = str(ctx.option("cover_layout") or "single").strip()
        if not cover or layout == "default":
            return

        local_path = await self._resolve_cover_local_path(context, cover, result)
        if local_path is None:
            result.log("封面路径不可读，已跳过")
            return

        try:
            yd_url = await self._ensure_yidian_image_url(
                context, cover, cache={}
            )
        except Exception as exc:  # noqa: BLE001
            result.log(f"封面预上传失败，改走页面上传：{exc}")
            yd_url = None

        try:
            if yd_url and await self._set_cover_from_existing_image(page, yd_url, result):
                return

            await self._ensure_cover_selector(context, page, local_path, result)
            await self._set_cover_from_selector(page, local_path, result)
        except Exception as exc:  # noqa: BLE001
            result.log(f"封面上传失败（可手动补）：{exc}")

    async def _apply_publish_options(
        self,
        ctx: PublishContext,
        context: BrowserContext,
        page: Page,
        result: PublishResult,
    ) -> None:
        layout = str(ctx.option("cover_layout") or "single").strip()
        layout_label = _COVER_LAYOUT_LABEL.get(layout, "单图")
        try:
            item = page.locator(".cover-type .item").filter(has_text=layout_label.split("（")[0])
            if await item.count():
                await item.first.click(timeout=5_000)
                await page.wait_for_timeout(400)
                result.log(f"封面类型：{layout_label}")
        except Exception as exc:  # noqa: BLE001
            result.log(f"设置封面类型失败：{exc}")

        await self._upload_cover_image(ctx, context, page, result)

        decl_key = str(ctx.option("content_declaration") or "none").strip()
        decl_label = _CONTENT_DECLARATION_LABEL.get(decl_key, "无需声明")
        try:
            # 限定在「内容声明」区域，避免点到封面单选
            section = page.locator("div").filter(has_text="内容声明").first
            target = section.locator(f"text={decl_label}").first
            if await target.is_visible(timeout=2_000):
                await target.click(timeout=5_000)
                result.log(f"内容声明：{decl_label}")
        except Exception as exc:  # noqa: BLE001
            result.log(f"设置内容声明失败：{exc}")

        if ctx.option("add_comment"):
            try:
                box = page.locator(".have-comment, .comment-model").first
                if await box.is_visible(timeout=2_000):
                    await box.click(timeout=5_000)
                    result.log("已勾选「添加评论」")
            except Exception as exc:  # noqa: BLE001
                result.log(f"勾选添加评论失败：{exc}")

    async def publish_via_dom(
        self, ctx: PublishContext, context: BrowserContext, page: Page
    ) -> PublishResult:
        result = PublishResult(success=False)
        await page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(2500)
        await self._dismiss_overlays(page)

        title_input = page.locator("input.post-title").first
        try:
            await title_input.wait_for(state="visible", timeout=15_000)
        except Exception as exc:  # noqa: BLE001
            if "articleEditor" not in page.url:
                raise PlatformApiError(
                    f"一点号未进入写文章页（当前 {page.url}），请确认已登录后重试"
                ) from exc
            raise PlatformApiError("一点号编辑器标题框未出现，页面可能改版") from exc

        title = str(ctx.payload.get("title") or ctx.title or "未命名文章")
        if len(title) < 5:
            title = (title + "……文章").strip()
        title = title[: self.max_title_length]
        await title_input.click()
        await title_input.fill(title)
        result.log(f"已填写标题：{title[:40]}")

        content = await self._rewrite_content_images(
            context, str(ctx.payload.get("content") or ctx.content or ""), result
        )
        if not await paste_html(page, self.body_selectors, content):
            raise PlatformApiError("一点号找不到正文编辑器，页面可能已改版")
        result.log(f"已写入正文 {len(content)} 字符")
        await page.wait_for_timeout(800)

        await self._apply_publish_options(ctx, context, page, result)

        draft = ctx.as_draft()
        buttons = self.draft_button_selectors if draft else self.publish_button_selectors
        if not await click_first_visible(page, buttons):
            if draft and await click_first_visible(page, self.publish_button_selectors):
                draft = False
            else:
                raise PlatformApiError("一点号找不到存草稿/发布按钮")

        await page.wait_for_timeout(2500)
        for sel in (
            "button:has-text('确定')",
            "button:has-text('确认')",
            "button.mp-btn-primary:has-text('确定')",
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
        result.message = f"一点号已{'存草稿' if draft else '提交'}（页面操作）"
        result.detail = {"mode": "dom", "draft": draft, "editor": EDITOR_URL}
        result.log(f"mode={'draft' if draft else 'publish'} url={page.url}")
        logger.info(f"[一点号] DOM 投递完成 draft={draft} url={page.url}")
        return result
