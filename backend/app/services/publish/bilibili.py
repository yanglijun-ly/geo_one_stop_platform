"""B 站专栏发布器。

旧版 creative/addupdate + article-text 编辑器已下线。
现对齐新版创作中心（york/read-editor）：
  - 图床仍用 /x/article/creative/article/upcover
  - 存草稿用 /x/dynamic/feed/article/draft/add
  - 结果链接：york/read-editor?aid={article_id}

B 站会过滤正文里的站外链接，也不支持表格和代码块，
所以 HTML 转换时按 BILIBILI_PROFILE 做了降级。

专栏标签由用户手动填写（如 #文案#），发文时自动拼到正文末尾。
"""

from __future__ import annotations

import base64
import html as html_lib
import json
import mimetypes
import re
import struct
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from playwright.async_api import BrowserContext, Page

from app.core.logging import logger
from app.models.enums import PublishPlatform
from app.schemas.publish import CredentialField
from app.services.publish.base import AdaptedContent, PublishContext, PublishResult
from app.services.publish.browser import BrowserPublisher, PlatformApiError
from app.services.publish.html import BILIBILI_PROFILE, make_summary
from app.services.publish.link_fetch import append_public_link
from app.services.publish.media import local_upload_path, option_list, resolve_cover

UPCOVER_API = "https://api.bilibili.com/x/article/creative/article/upcover"
DRAFT_ADD_API = "https://api.bilibili.com/x/dynamic/feed/article/draft/add"
SPACE_ARTICLE_API = "https://api.bilibili.com/x/space/article"
EDITOR_URL = "https://member.bilibili.com/york/read-editor"
EDITOR_VERSION = "eva3-4.0.0"
# PrivateRange: ALL=2 SELF=1 CHARGE=0
PRIVATE_ALL = 2
PRIVATE_SELF = 1

_IMG_SRC_RE = re.compile(
    r'<img\b[^>]*?\bsrc=["\']([^"\']+)["\']',
    flags=re.IGNORECASE,
)
_BLOCK_SPLIT_RE = re.compile(
    r"(</(?:p|div|h[1-6]|li|blockquote|figure|tr)>|<br\s*/?>)",
    flags=re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")
_BILI_CDN_HINTS = ("hdslb.com", "biliimg.com", "bilivideo.com")
_BANNER_PATH_HINTS = ("/bfs/article/", "/bfs/new_dyn/banner/", "/bfs/archive/")


def normalize_column_tags(raw: str) -> str:
    """把用户输入规整成 `#标签#` 形式，多个用空格分隔。

    支持：`#文案#`、`文案`、`#文案# #科技#`、`文案,科技`。
    """
    tokens = re.split(r"[\s,，、]+", (raw or "").strip())
    tags: list[str] = []
    for token in tokens:
        inner = token.strip().strip("#").strip()
        if inner:
            tags.append(f"#{inner}#")
    return " ".join(tags)


def _is_bili_cdn(url: str) -> bool:
    lower = (url or "").lower()
    return any(h in lower for h in _BILI_CDN_HINTS)


def _normalize_bili_cdn_url(url: str) -> str:
    """统一成 https，并把 article.biliimg.com 归一到 i0.hdslb.com。"""
    value = (url or "").strip().replace("http://", "https://")
    if value.startswith("//"):
        value = "https:" + value
    value = re.sub(
        r"^https://article\.biliimg\.com/",
        "https://i0.hdslb.com/",
        value,
        flags=re.IGNORECASE,
    )
    return value


def _is_valid_banner_url(url: str) -> bool:
    lower = _normalize_bili_cdn_url(url).lower()
    return _is_bili_cdn(lower) and any(h in lower for h in _BANNER_PATH_HINTS)


def _guess_mime(path: Path | None, fallback: str = "image/jpeg") -> str:
    if path is None:
        return fallback
    mime, _ = mimetypes.guess_type(str(path))
    return mime or fallback


def _sniff_image(data: bytes) -> tuple[str, str]:
    """根据魔数判断扩展名与 MIME，避免扩展名撒谎导致 upcover 拒收。"""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:2] == b"\xff\xd8":
        return "jpg", "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    return "jpg", "image/jpeg"


def _to_data_url(data: bytes, mime: str) -> str:
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _image_meta(data: bytes) -> tuple[int, int, int]:
    """返回 (width, height, size_bytes)，解析失败时给保守默认值。"""
    size = len(data)
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
            w, h = struct.unpack(">II", data[16:24])
            return int(w), int(h), size
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    break
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2):
                    h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                    return int(w), int(h), size
                length = struct.unpack(">H", data[i + 2 : i + 4])[0]
                i += 2 + length
    except Exception:  # noqa: BLE001
        pass
    return 800, 600, size


def _text_node(words: str, *, bold: bool = False) -> dict[str, Any]:
    style: dict[str, Any] = {}
    if bold:
        style["bold"] = True
    return {
        "node_type": 1,
        "word": {"words": words, "font_size": 17, "style": style},
    }


def _text_paragraph(nodes: list[dict[str, Any]]) -> dict[str, Any]:
    return {"para_type": 1, "format": {}, "text": {"nodes": nodes}}


def _pic_paragraph(url: str, width: int, height: int, size: int) -> dict[str, Any]:
    return {
        "para_type": 2,
        "pic": {
            "pics": [
                {
                    "url": url,
                    "width": width,
                    "height": height,
                    "size": size / 1024.0,  # KB，创作中心里常见浮点
                }
            ],
            "style": 0,
        },
    }


def html_to_opus_paragraphs(
    html: str, *, image_meta: dict[str, tuple[int, int, int]] | None = None
) -> list[dict[str, Any]]:
    """把清洗后的 HTML 粗转成新版专栏 opus.paragraphs（正文+配图）。"""
    meta = image_meta or {}
    paragraphs: list[dict[str, Any]] = []
    chunks = _BLOCK_SPLIT_RE.split(html or "")
    for chunk in chunks:
        if not chunk or _BLOCK_SPLIT_RE.fullmatch(chunk):
            continue
        for img in _IMG_SRC_RE.finditer(chunk):
            src = img.group(1)
            w, h, sz = meta.get(src, (800, 600, 100_000))
            paragraphs.append(_pic_paragraph(src, w, h, sz))
        text = html_lib.unescape(re.sub(r"\s+", " ", _TAG_RE.sub(" ", chunk))).strip()
        if text:
            paragraphs.append(_text_paragraph([_text_node(text)]))
    if not paragraphs:
        paragraphs.append(_text_paragraph([_text_node(" ")]))
    return paragraphs


class BilibiliPublisher(BrowserPublisher):
    platform = PublishPlatform.BILIBILI
    name = "哔哩哔哩专栏"
    implemented = True
    max_title_length = 40
    supports_markdown = False
    supports_cover = True
    supports_tags = True
    notes = (
        "投稿到专栏新版编辑器（york）。"
        "正文配图会先上传 B 站图床；草稿走新版 draft/add，"
        "结果链接为 york/read-editor?aid=…（旧版编辑器已下线不可用）；"
        "专栏标签会拼接到正文末尾。话题与文集暂不支持配置。"
    )

    login_url = "https://passport.bilibili.com/login"
    home_url = "https://member.bilibili.com/platform/home"
    content_list_urls = (
        "https://member.bilibili.com/platform/upload-manager/article",
        "https://member.bilibili.com/platform/upload-manager/opus",
    )
    published_link_patterns = (r"www\.bilibili\.com/read/cv\d+",)
    published_list_tab_selectors = (
        "text=已发布",
        "text=已通过",
        ".tab-item:has-text('已发布')",
    )
    html_profile = BILIBILI_PROFILE
    supports_schedule = True

    def option_fields(self) -> list[CredentialField]:
        return [
            self.publish_mode_field(),
            CredentialField(
                key="column_tags",
                label="专栏标签",
                type="text",
                placeholder="#文案#",
                help_text=(
                    "手动输入，格式如 #文案#；多个用空格分隔，"
                    "例如 #文案# #科技#。发文时会自动拼到正文末尾。"
                ),
            ),
            CredentialField(
                key="visibility",
                label="可见范围",
                type="select",
                default="public",
                options=[
                    {"label": "所有人可见", "value": "public"},
                    {
                        "label": "仅自己可见（将不支持分享、商业推广）",
                        "value": "private",
                    },
                ],
            ),
            CredentialField(
                key="custom_cover",
                label="自定义封面",
                type="switch",
                default=False,
                help_text="未设置自定义封面则自动抓取正文开头部分文字作为封面。",
            ),
            CredentialField(
                key="cover_image",
                label="封面图",
                type="image",
                help_text="开启「自定义封面」后请上传；不开启可留空。本地图会自动上传到 B 站。",
            ),
            CredentialField(
                key="comment_enabled",
                label="评论开关",
                type="switch",
                default=True,
                help_text="关闭后，用户无法在你的专栏发表评论。",
            ),
            CredentialField(
                key="featured_comments",
                label="精选评论",
                type="switch",
                default=False,
                help_text="开启后，经过你筛选的评论才会向用户展示。",
            ),
            CredentialField(
                key="schedule_enabled",
                label="定时发布",
                type="switch",
                default=False,
                help_text="可选时间为当前+2小时~7天内，设置时间以北京时间 UTC+8 为准。",
            ),
            CredentialField(
                key="schedule_at",
                label="定时发布时间",
                type="datetime",
                help_text="仅在开启「定时发布」时生效。",
            ),
            CredentialField(
                key="creation_declaration",
                label="创作声明",
                type="checkboxes",
                default=[],
                options=[
                    {
                        "label": "声明此文章为原创，未经授权禁止转载",
                        "value": "original",
                    },
                    {
                        "label": "AI辅助创作声明（勾选后将标识内容使用人工智能合成技术）",
                        "value": "ai_assisted",
                    },
                ],
                help_text="可多选，也可都不选。话题与文集暂不支持配置。",
            ),
        ]

    def adapt(self, ctx: PublishContext) -> AdaptedContent:
        """先走通用 HTML 转换，再把专栏标签拼到正文末尾。"""
        adapted = super().adapt(ctx)
        tags = normalize_column_tags(str(ctx.option("column_tags") or ""))
        if not tags:
            return adapted

        content = adapted.content.rstrip()
        if tags in content:
            return adapted

        content = f"{content}\n<p>{tags}</p>"
        return AdaptedContent(
            title=adapted.title,
            content=content,
            warnings=adapted.warnings + [f"已将专栏标签拼到正文末尾：{tags}"],
        )

    def validate(self, ctx: PublishContext) -> list[str]:
        missing = super().validate(ctx)
        if ctx.option("custom_cover", False) and not resolve_cover(ctx):
            missing.append("已开启自定义封面，请上传封面图")
        if ctx.option("schedule_enabled", False) and not ctx.option("schedule_at"):
            missing.append("已开启定时发布，请填写定时发布时间")
        return missing

    # ---------------- 登录 ----------------

    password_tab_selectors = (
        "div.login-tab-item:has-text('密码登录')",
        "span:has-text('密码登录')",
        "text=密码登录",
    )
    username_selector = (
        "input#login-username, input[placeholder*='账号'], input[placeholder*='手机号']"
    )
    password_selector = (
        "input#login-passwd, input[type='password'], input[placeholder*='密码']"
    )
    submit_selectors = (
        "div.btn_primary:has-text('登录')",
        ".btn-login",
        "button:has-text('登录')",
    )

    async def detect_login(self, context: BrowserContext, page: Page) -> bool:
        return bool(await self.cookie_value(context, "SESSDATA")) and bool(
            await self.cookie_value(context, "bili_jct")
        )

    async def fetch_published_links(self, ctx: PublishContext) -> list[dict[str, str]]:
        """从 B 站个人空间专栏列表抓取已发布文章（排除草稿）。"""
        from app.services.browser import has_profile

        key = self.profile_key(ctx.account_id)
        if not has_profile(key):
            return []

        collected: list[dict[str, str]] = []
        seen: set[str] = set()
        patterns = self.published_link_patterns

        async with self.session(ctx.account_id, headless=True) as (context, page):
            try:
                await page.goto(self.home_url, wait_until="domcontentloaded", timeout=60_000)
                await page.wait_for_timeout(1500)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[{key}] 打开创作中心失败，跳过链接抓取: {exc}")
                return []

            if not await self._safe_detect(context, page):
                logger.warning(f"[{key}] 登录态无效，跳过链接抓取")
                return []

            mid = await self.cookie_value(context, "DedeUserID")
            if not mid:
                logger.warning(f"[{key}] 未获取到 B 站 mid，跳过链接抓取")
                return collected

            page_no = 1
            while page_no <= 100:
                try:
                    resp = await context.request.get(
                        SPACE_ARTICLE_API,
                        params={"mid": mid, "pn": str(page_no), "ps": "30", "sort": "0"},
                        headers={"referer": self.home_url},
                        timeout=60_000,
                    )
                    if not resp.ok:
                        break
                    body = await resp.json()
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"[{key}] 抓取 B 站专栏列表失败 pn={page_no}: {exc}")
                    break

                if body.get("code") not in (0, None):
                    break

                data = body.get("data") or {}
                articles = data.get("articles") or []
                if not articles:
                    break

                for article in articles:
                    if not isinstance(article, dict):
                        continue
                    cvid = article.get("id")
                    if not cvid:
                        continue
                    publish_time = int(article.get("publish_time") or 0)
                    if publish_time <= 0:
                        continue
                    append_public_link(
                        collected,
                        seen,
                        url=f"https://www.bilibili.com/read/cv{cvid}",
                        title=str(article.get("title") or ""),
                        patterns=patterns,
                    )

                total_count = int(data.get("count") or 0)
                if page_no * 30 >= total_count:
                    break
                page_no += 1

        logger.info(f"[{key}] 抓取已发链接 {len(collected)} 条（空间专栏-已发布）")
        return collected

    # ---------------- 图片上传 ----------------

    async def _load_image_bytes(
        self, context: BrowserContext, src: str
    ) -> tuple[bytes, str] | None:
        src = (src or "").strip()
        if not src:
            return None
        if src.startswith("data:image/"):
            try:
                header, encoded = src.split(",", 1)
                mime = header.split(";")[0].split(":", 1)[1] or "image/jpeg"
                return base64.b64decode(encoded), mime
            except Exception:  # noqa: BLE001
                return None

        local = local_upload_path(src)
        if local is not None:
            return local.read_bytes(), _guess_mime(local)

        if src.startswith(("http://", "https://")):
            if _is_bili_cdn(src):
                return None
            try:
                resp = await context.request.get(src, timeout=60_000)
                if not resp.ok:
                    return None
                mime = resp.headers.get("content-type") or "image/jpeg"
                mime = mime.split(";")[0].strip() or "image/jpeg"
                return await resp.body(), mime
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[B站专栏] 下载外链图片失败 {src}: {exc}")
                return None

        name = src.rsplit("/", 1)[-1]
        local2 = local_upload_path(f"/uploads/{name}")
        if local2 is not None:
            return local2.read_bytes(), _guess_mime(local2)
        return None

    async def _upload_article_image(
        self,
        context: BrowserContext,
        data: bytes,
        mime: str,
        *,
        csrf: str,
        as_banner: bool = False,
    ) -> str:
        """上传到专栏图床，返回 https CDN 地址。

        优先走 multipart binary（更接近创作中心），失败再回落到 base64 cover。
        as_banner=True 时额外尝试带上可能触发 banner 路径的字段。
        """
        ext, sniffed = _sniff_image(data)
        mime = sniffed or mime or "image/jpeg"
        headers = {
            "origin": "https://member.bilibili.com",
            "referer": EDITOR_URL,
        }

        # 1) multipart binary（参考创作中心 / 第三方图床插件）
        try:
            form: dict[str, Any] = {
                "csrf": csrf,
                "binary": {
                    "name": f"image.{ext}",
                    "mimeType": mime,
                    "buffer": data,
                },
            }
            if as_banner:
                form["type"] = "banner"
            resp = await context.request.post(
                UPCOVER_API,
                multipart=form,
                headers=headers,
                timeout=120_000,
            )
            if resp.ok:
                payload = await resp.json()
                if payload.get("code") == 0:
                    url = str((payload.get("data") or {}).get("url") or "").strip()
                    if url:
                        return _normalize_bili_cdn_url(url)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[B站专栏] multipart 上传失败，改用 base64：{exc}")

        # 2) base64 cover（旧路径，正文图通常落到 article.biliimg.com/new_dyn）
        data_url = _to_data_url(data, mime)
        form2: dict[str, str] = {"csrf": csrf, "cover": data_url}
        if as_banner:
            form2["type"] = "banner"
        resp = await context.request.post(
            UPCOVER_API,
            form=form2,
            headers=headers,
            timeout=120_000,
        )
        if not resp.ok:
            raise PlatformApiError(f"上传图片失败 HTTP {resp.status}")
        payload = await resp.json()
        if payload.get("code") != 0:
            raise PlatformApiError(
                f"上传图片失败 code={payload.get('code')}：{payload.get('message')}"
            )
        url = str((payload.get("data") or {}).get("url") or "").strip()
        if not url:
            raise PlatformApiError(f"上传图片成功但未返回 url：{payload}")
        return _normalize_bili_cdn_url(url)

    async def _ensure_bili_image_url(
        self,
        context: BrowserContext,
        src: str,
        *,
        csrf: str,
        cache: dict[str, str],
        meta_cache: dict[str, tuple[int, int, int]] | None = None,
        as_banner: bool = False,
    ) -> str | None:
        cache_key = f"{'banner:' if as_banner else ''}{src}"
        if not src:
            return None
        if cache_key in cache:
            return cache[cache_key]
        if _is_bili_cdn(src):
            https_url = _normalize_bili_cdn_url(src)
            cache[cache_key] = https_url
            return https_url

        loaded = await self._load_image_bytes(context, src)
        if loaded is None:
            logger.warning(f"[B站专栏] 无法读取图片，保留原地址：{src[:120]}")
            return None
        data, mime = loaded
        url = await self._upload_article_image(
            context, data, mime, csrf=csrf, as_banner=as_banner
        )
        cache[cache_key] = url
        if meta_cache is not None:
            meta_cache[url] = _image_meta(data)
        logger.info(f"[B站专栏] 图片已上传图床：{src[:60]} -> {url}")
        return url

    async def _rewrite_content_images(
        self, context: BrowserContext, html: str, *, csrf: str
    ) -> tuple[str, list[str], dict[str, tuple[int, int, int]]]:
        """把正文 <img> 换成 B 站图床地址，并收集 CDN URL 与尺寸信息。"""
        cache: dict[str, str] = {}
        meta_cache: dict[str, tuple[int, int, int]] = {}
        urls: list[str] = []
        rewritten = html or ""
        for src in _IMG_SRC_RE.findall(rewritten):
            bili_url = await self._ensure_bili_image_url(
                context, src, csrf=csrf, cache=cache, meta_cache=meta_cache
            )
            if not bili_url:
                continue
            if bili_url not in urls:
                urls.append(bili_url)
            rewritten = rewritten.replace(f'src="{src}"', f'src="{bili_url}"')
            rewritten = rewritten.replace(f"src='{src}'", f"src='{bili_url}'")
        return rewritten, urls, meta_cache

    # ---------------- 投递 ----------------

    async def _json_post(
        self,
        context: BrowserContext,
        url: str,
        payload: dict[str, Any],
        *,
        csrf: str,
    ) -> dict[str, Any]:
        full_url = f"{url}?{urlencode({'csrf': csrf})}"
        resp = await context.request.post(
            full_url,
            data=json.dumps(payload, ensure_ascii=False),
            headers={
                "origin": "https://member.bilibili.com",
                "referer": EDITOR_URL,
                "content-type": "application/json;charset=UTF-8",
                "accept": "application/json, text/plain, */*",
            },
            timeout=60_000,
        )
        if not resp.ok:
            raise PlatformApiError(f"{url} 返回 HTTP {resp.status}")
        data = await resp.json()
        if data.get("code") != 0:
            raise PlatformApiError(
                f"B 站接口返回 code={data.get('code')}：{data.get('message')}"
            )
        return data.get("data") or {}

    async def _build_new_draft_arg(
        self, ctx: PublishContext, context: BrowserContext
    ) -> tuple[dict[str, Any], str, int, str]:
        """构造新版 draft/add 的 arg，返回 (arg, cover_warning, img_count, csrf)。"""
        csrf = await self.cookie_value(context, "bili_jct")
        if not csrf:
            raise PlatformApiError("拿不到 bili_jct，登录态可能不完整")

        content, image_urls, image_meta = await self._rewrite_content_images(
            context, str(ctx.payload.get("content") or ""), csrf=csrf
        )
        summary = (ctx.summary or make_summary(content, 80))[:250]
        declarations = option_list(ctx, "creation_declaration")
        is_original = "original" in declarations
        is_ai = "ai_assisted" in declarations

        cover = ""
        cover_warning = ""
        if ctx.option("custom_cover", False):
            raw_cover = resolve_cover(ctx)
            if raw_cover:
                uploaded = await self._ensure_bili_image_url(
                    context,
                    raw_cover,
                    csrf=csrf,
                    cache={},
                    meta_cache=image_meta,
                    as_banner=True,
                )
                if uploaded and _is_valid_banner_url(uploaded):
                    cover = uploaded
                elif uploaded:
                    # 新版草稿封面字段是 image_urls；new_dyn 正文图偶发可用，优先尝试
                    cover = uploaded
                    cover_warning = (
                        "自定义封面 CDN 非标准 banner 路径，已按新版 image_urls 提交；"
                        f"若封面异常可到编辑器手动更换（{uploaded}）"
                    )
                    logger.warning(f"[B站专栏] {cover_warning}")
                else:
                    raise PlatformApiError(
                        "自定义封面上传到 B 站图床失败，请换一张图或稍后重试"
                    )

        paragraphs = html_to_opus_paragraphs(content, image_meta=image_meta)
        private_pub = (
            PRIVATE_ALL
            if ctx.option("visibility", "public") == "public"
            else PRIVATE_SELF
        )
        arg: dict[str, Any] = {
            "type": 4,
            "template_id": 1,
            "category_id": 7,
            "title": ctx.payload["title"],
            "private_pub": private_pub,
            "reprint": 0 if is_original else 1,
            "original": 1 if is_original else 0,
            "list_id": 0,
            "comment_selected": 1 if ctx.option("featured_comments", False) else 0,
            "up_closed_reply": 0 if ctx.option("comment_enabled", True) else 1,
            "timer_pub_time": 0,
            "only_fans_level": 0,
            "only_fans_dnd": 0,
            "summary": summary,
            "opus": {
                "opus_source": 2,
                "title": ctx.payload["title"],
                "content": {"paragraphs": paragraphs},
                "pub_info": {"editor_version": EDITOR_VERSION},
                "attachments": {"is_aigc": 1 if is_ai else 0},
            },
        }
        if cover:
            arg["image_urls"] = [cover]
        if ctx.option("schedule_enabled", False) and ctx.option("schedule_at"):
            # 前端 datetime 可能是 ISO；新版要秒级时间戳。解析失败则忽略。
            raw_ts = str(ctx.option("schedule_at") or "").strip()
            try:
                from datetime import datetime

                dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                arg["timer_pub_time"] = int(dt.timestamp())
            except Exception:  # noqa: BLE001
                logger.warning(f"[B站专栏] 无法解析定时发布时间：{raw_ts}")
        return arg, cover_warning, len(image_urls), csrf

    async def publish_via_api(
        self, ctx: PublishContext, context: BrowserContext, page: Page
    ) -> PublishResult:
        result = PublishResult(success=False)
        arg, cover_warning, body_image_count, csrf = await self._build_new_draft_arg(
            ctx, context
        )
        if cover_warning:
            result.log(cover_warning)

        data = await self._json_post(
            context, DRAFT_ADD_API, {"arg": arg}, csrf=csrf
        )
        aid = data.get("article_id") or data.get("aid") or data.get("id")
        if not aid:
            raise PlatformApiError(f"新版存草稿没拿到 article_id：{data}")
        result.log(f"已存新版草稿 article_id={aid}")
        if body_image_count:
            result.log(f"正文配图已上传图床并写入 opus（{body_image_count} 张）")
        if arg.get("image_urls"):
            result.log(f"已设置封面：{arg['image_urls'][0]}")
        tags = normalize_column_tags(str(ctx.option("column_tags") or ""))
        if tags:
            result.log(f"正文末尾已拼接专栏标签：{tags}")

        draft_url = self._draft_editor_url(aid)
        if ctx.as_draft():
            result.success = True
            result.url = draft_url
            result.message = "已存为 B 站专栏草稿（新版编辑器），可打开结果链接继续编辑/发布"
            result.detail = {"aid": aid, "mode": "draft", "column_tags": tags}
            return result

        # 正式发布：打开新版编辑器点「发布」（create/opus 需 WBI，页面操作更稳）
        await page.goto(draft_url, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3000)
        await self._dismiss_editor_blocker(page)
        clicked = False
        for text in ("发布", "提交文章", "立即投稿"):
            btn = page.locator(f"button:has-text('{text}')").first
            try:
                if await btn.is_visible(timeout=2000):
                    await btn.click(timeout=10_000)
                    clicked = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if not clicked:
            result.success = True
            result.url = draft_url
            result.message = "草稿已保存，但自动点击发布失败，请打开结果链接手动发布"
            result.detail = {"aid": aid, "mode": "draft", "column_tags": tags}
            return result
        await page.wait_for_timeout(5000)
        result.success = True
        result.url = f"https://www.bilibili.com/read/cv{aid}"
        result.message = "已提交发布（新版编辑器），需等待平台审核"
        result.detail = {"aid": aid, "mode": "publish", "column_tags": tags}
        return result

    @staticmethod
    def _draft_editor_url(aid: Any) -> str:
        """新版编辑器用 ?aid= 打开草稿（无 type 时视为 DRAFT）。"""
        if aid:
            return f"{EDITOR_URL}?aid={aid}"
        return "https://member.bilibili.com/platform/upload-manager/opus"


    async def _dismiss_editor_blocker(self, page: Page) -> None:
        """旧版停用弹窗 / 其它遮罩：能点「前往」就点，否则关弹窗。"""
        for selector in (
            "button:has-text('前往')",
            "text=前往",
            ".bili-modal button:has-text('前往')",
            "button:has-text('知道了')",
            "button:has-text('我知道了')",
        ):
            loc = page.locator(selector).first
            try:
                if await loc.is_visible(timeout=1500):
                    await loc.click(timeout=3000)
                    await page.wait_for_timeout(2000)
                    return
            except Exception:  # noqa: BLE001
                continue

    async def publish_via_dom(
        self, ctx: PublishContext, context: BrowserContext, page: Page
    ) -> PublishResult:
        result = PublishResult(success=False)
        csrf = await self.cookie_value(context, "bili_jct")
        content = str(ctx.payload.get("content") or "")
        if csrf:
            content, image_urls, _meta = await self._rewrite_content_images(
                context, content, csrf=csrf
            )
            if image_urls:
                result.log(f"正文配图已上传图床 {len(image_urls)} 张（粘贴前替换）")

        await page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3000)
        await self._dismiss_editor_blocker(page)
        if "read/editor" in page.url and "york" not in page.url:
            await self._dismiss_editor_blocker(page)
            if "york" not in page.url:
                await page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=60_000)
                await page.wait_for_timeout(3000)

        captured: dict[str, str] = {}

        async def _on_response(response) -> None:  # type: ignore[no-untyped-def]
            try:
                url = (response.url or "").lower()
                if not any(
                    tip in url
                    for tip in (
                        "addupdate",
                        "article/submit",
                        "draft",
                        "opus",
                        "creative",
                    )
                ):
                    return
                if response.status != 200:
                    return
                data = await response.json()
                payload = (data or {}).get("data") or {}
                if not isinstance(payload, dict):
                    return
                for key in ("aid", "id", "cvid", "article_id"):
                    value = payload.get(key)
                    if value:
                        captured["aid"] = str(value)
                        return
            except Exception:  # noqa: BLE001
                return

        page.on("response", _on_response)

        title_box = page.locator(
            "textarea[placeholder*='标题'], input[placeholder*='标题']"
        ).first
        await title_box.wait_for(state="visible", timeout=30_000)
        await title_box.fill(ctx.payload["title"], timeout=20_000)
        result.log("已填写标题")

        editor = page.locator("div[contenteditable='true']").first
        await editor.click()
        await editor.evaluate(
            """(el, html) => {
                const dt = new DataTransfer();
                dt.setData('text/html', html);
                el.dispatchEvent(new ClipboardEvent('paste', {
                    clipboardData: dt, bubbles: true, cancelable: true,
                }));
            }""",
            content,
        )
        await page.wait_for_timeout(4000)
        result.log("已粘贴正文")
        tags = normalize_column_tags(str(ctx.option("column_tags") or ""))
        if tags:
            result.log(f"正文末尾已拼接专栏标签：{tags}")

        if ctx.as_draft():
            button_candidates = ("保存为草稿", "存草稿", "保存草稿")
        else:
            button_candidates = ("发布", "提交文章", "立即投稿")
        clicked = False
        button_text = button_candidates[0]
        for text in button_candidates:
            btn = page.locator(f"button:has-text('{text}')").first
            try:
                if await btn.is_visible(timeout=2000):
                    await btn.click(timeout=10_000)
                    clicked = True
                    button_text = text
                    break
            except Exception:  # noqa: BLE001
                continue
        if not clicked:
            raise PlatformApiError(
                f"新版编辑器找不到提交按钮（尝试：{'/'.join(button_candidates)}）"
            )
        await page.wait_for_timeout(5000)

        aid = captured.get("aid")
        if not aid:
            match = re.search(r"[?&](?:aid|id)=(\d+)", page.url)
            if match:
                aid = match.group(1)

        result.success = True
        if ctx.as_draft():
            result.url = (
                self._draft_editor_url(aid)
                if aid
                else "https://member.bilibili.com/platform/upload-manager/article"
            )
            result.message = (
                f"已通过页面操作{button_text}"
                + (f"（aid={aid}）" if aid else "；请到创作中心「专栏稿件」查看草稿")
            )
        else:
            result.url = (
                f"https://www.bilibili.com/read/cv{aid}" if aid else page.url
            )
            result.message = f"已通过页面操作{button_text}"
        result.detail = {
            "mode": "draft" if ctx.as_draft() else "publish",
            "column_tags": tags,
            "aid": aid or "",
        }
        logger.info(f"[B站专栏] 页面操作投递完成 url={result.url}")
        return result
