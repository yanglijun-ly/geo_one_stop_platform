"""知乎发布器。

知乎没有对外 API，但专栏后台自己在调 zhuanlan.zhihu.com/api/articles 这套接口，
带上登录 Cookie 和 _xsrf 就能用。流程是：建草稿 → 写入正文 → （可选）绑话题 / 封面 → （可选）发布。
接口变了就回落到 /write 页面直接操作编辑器。

封面需落到知乎图床（pic*.zhimg.com）才能作为 titleImage；
话题通过搜索后 POST /articles/{id}/topics 绑定，留空则跳过。

知乎风控偏严，登录后尽量复用同一个 profile，不要频繁重登。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
import re
from email.utils import formatdate
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from playwright.async_api import BrowserContext, Page

from app.core.config import BACKEND_DIR
from app.core.logging import logger
from app.models.enums import PublishPlatform
from app.schemas.publish import CredentialField
from app.services.publish.base import PublishContext, PublishResult
from app.services.publish.browser import BrowserPublisher, PlatformApiError
from app.services.publish.html import ZHIHU_PROFILE
from app.services.publish.link_fetch import append_public_link, normalize_public_url
from app.services.publish.media import local_upload_path, resolve_cover

API_ROOT = "https://zhuanlan.zhihu.com/api/articles"
WRITE_URL = "https://zhuanlan.zhihu.com/write"
IMAGE_UPLOAD_API = "https://api.zhihu.com/images"
IMAGE_HOST = "https://pic1.zhimg.com/80"
OSS_ENDPOINT = "https://zhihu-pics-upload.zhimg.com"
OSS_BUCKET = "zhihu-pics"
TOPIC_AUTOCOMPLETE = "https://zhuanlan.zhihu.com/api/autocomplete/topics"
MAX_TOPICS = 3

_IMG_SRC_RE = re.compile(
    r'<img\b[^>]*?\bsrc=["\']([^"\']+)["\']',
    flags=re.IGNORECASE,
)


def _sniff_image(data: bytes) -> tuple[str, str]:
    """返回 (扩展名无点, mime)。"""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if data.startswith(b"\x89PNG"):
        return "png", "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return "jpg", "image/jpeg"


def _is_zhihu_cdn(url: str) -> bool:
    return "zhimg.com" in (url or "").lower()


def _parse_topic_names(ctx: PublishContext) -> list[str]:
    """话题选项：逗号/中文逗号/顿号分隔；也兼容 list。最多 3 个。"""
    raw: Any = ctx.option("topics", "")
    if isinstance(raw, list):
        parts = [str(item).strip() for item in raw if item]
    else:
        text = str(raw or "").strip()
        for sep in ("，", ",", "、", ";", "；", "\n", "\t"):
            text = text.replace(sep, " ")
        parts = [part.strip() for part in text.split() if part.strip()]
    seen: set[str] = set()
    out: list[str] = []
    for name in parts:
        if name in seen:
            continue
        seen.add(name)
        out.append(name)
        if len(out) >= MAX_TOPICS:
            break
    return out


class ZhihuPublisher(BrowserPublisher):
    platform = PublishPlatform.ZHIHU
    name = "知乎"
    implemented = True
    max_title_length = 100
    supports_markdown = True
    supports_cover = True
    supports_tags = True
    notes = (
        "走专栏草稿接口投递，登录态由浏览器持久化。"
        "封面图与文章话题均为可选；正文配图会自动上传到知乎图床。"
        "风控较严，建议控制发布频率。"
    )

    login_url = "https://www.zhihu.com/signin"
    home_url = "https://www.zhihu.com/"
    content_list_urls: tuple[str, ...] = ()
    published_link_patterns = (r"zhuanlan\.zhihu\.com/p/\d+",)
    html_profile = ZHIHU_PROFILE

    def option_fields(self) -> list[CredentialField]:
        return [
            self.publish_mode_field(),
            CredentialField(
                key="cover_image",
                label="封面图",
                type="image",
                help_text="可选。留空则不设标题图；本地图会先上传到知乎图床。",
            ),
            CredentialField(
                key="topics",
                label="文章话题",
                type="text",
                placeholder="例如：人工智能, 编程",
                help_text="可选。多个话题用逗号分隔，最多 3 个；留空则不添加。",
            ),
            CredentialField(
                key="column_id",
                label="收录专栏 ID",
                type="text",
                help_text="留空表示不投稿到专栏。专栏地址 zhuanlan.zhihu.com/c_123456 里的 c_123456。",
            ),
            CredentialField(
                key="comment_permission",
                label="评论权限",
                type="select",
                default="anyone",
                options=[
                    {"label": "所有人可评论", "value": "anyone"},
                    {"label": "我关注的人可评论", "value": "following"},
                    {"label": "关闭评论", "value": "nobody"},
                ],
            ),
        ]

    # ---------------- 登录 ----------------

    password_tab_selectors = (
        "div.SignFlow-tab:has-text('密码登录')",
        "button:has-text('密码登录')",
        "text=密码登录",
    )
    username_selector = "input[name='username']"
    password_selector = "input[name='password']"
    submit_selectors = (
        "button[type='submit']:has-text('登录')",
        "button.SignFlow-submitButton",
        "button[type='submit']",
    )

    async def detect_login(self, context: BrowserContext, page: Page) -> bool:
        return bool(await self.cookie_value(context, "z_c0"))

    async def fetch_published_links(self, ctx: PublishContext) -> list[dict[str, str]]:
        """从个人主页 /people/{url_token}/posts 抓取已发布文章链接。"""
        from app.services.browser import has_profile

        key = self.profile_key(ctx.account_id)
        if not has_profile(key):
            return []

        collected: list[dict[str, str]] = []
        seen: set[str] = set()
        patterns = (r"zhuanlan\.zhihu\.com/p/\d+",)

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
                me = await self._api_get(
                    context, "https://www.zhihu.com/api/v4/me?include=account_status"
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[{key}] 获取知乎账号信息失败: {exc}")
                return []

            url_token = str(me.get("url_token") or "").strip()
            if not url_token:
                logger.warning(f"[{key}] 未获取到知乎 url_token")
                return []

            posts_url = f"https://www.zhihu.com/people/{url_token}/posts"
            try:
                await page.goto(posts_url, wait_until="domcontentloaded", timeout=60_000)
                await page.wait_for_timeout(2000)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[{key}] 打开个人主页文章列表失败: {exc}")
                return []

            stable_rounds = 0
            for _ in range(40):
                items: list[dict[str, str]] = await page.evaluate(
                    """() => {
                        const out = [];
                        const seen = new Set();
                        for (const a of document.querySelectorAll('a[href*="zhuanlan.zhihu.com/p/"]')) {
                            const href = (a.href || '').split('#')[0].split('?')[0];
                            if (!href || seen.has(href)) continue;
                            if (href.includes('/edit')) continue;
                            seen.add(href);
                            out.push({
                                url: href,
                                title: (a.innerText || a.textContent || '').trim().slice(0, 200),
                            });
                        }
                        return out;
                    }"""
                )
                before = len(seen)
                for item in items or []:
                    append_public_link(
                        collected,
                        seen,
                        url=str(item.get("url") or ""),
                        title=str(item.get("title") or ""),
                        patterns=patterns,
                    )
                if len(seen) == before:
                    stable_rounds += 1
                    if stable_rounds >= 3:
                        break
                else:
                    stable_rounds = 0
                await page.mouse.wheel(0, 2800)
                await page.wait_for_timeout(900)

            # 兜底：若页面未渲染出链接，再读 members API（仅保留公开 p/ 链接）
            if not collected:
                offset = 0
                limit = 20
                while offset <= 500:
                    api_url = (
                        f"https://www.zhihu.com/api/v4/members/{url_token}/articles"
                        f"?offset={offset}&limit={limit}"
                    )
                    try:
                        data = await self._api_get(context, api_url)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            f"[{key}] 抓取知乎文章列表失败 offset={offset}: {exc}"
                        )
                        break

                    items = data.get("data") or []
                    if not items:
                        break

                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        url = normalize_public_url(str(item.get("url") or ""))
                        state = str(item.get("state") or "").lower()
                        if state in {"draft", "deleted"}:
                            continue
                        if state and state not in {"published", "normal"}:
                            continue
                        if item.get("is_deleted"):
                            continue
                        if "/edit" in url.lower():
                            continue
                        if "/p/" not in url:
                            continue
                        append_public_link(
                            collected,
                            seen,
                            url=url,
                            title=str(item.get("title") or ""),
                            patterns=patterns,
                        )

                    paging = data.get("paging") or {}
                    if paging.get("is_end"):
                        break
                    offset += len(items)

        logger.info(f"[{key}] 抓取已发链接 {len(collected)} 条（个人主页-已发布）")
        return collected

    # ---------------- HTTP ----------------

    async def _api_get(self, context: BrowserContext, url: str) -> Any:
        xsrf = await self.cookie_value(context, "_xsrf")
        headers = {
            "x-xsrftoken": xsrf or "",
            "x-requested-with": "fetch",
            "referer": "https://www.zhihu.com/",
        }
        resp = await context.request.get(url, headers=headers, timeout=60_000)
        body = await resp.text()
        if not resp.ok:
            raise PlatformApiError(f"GET {url} 返回 {resp.status}：{body[:200]}")
        try:
            return json.loads(body) if body else {}
        except json.JSONDecodeError as exc:
            raise PlatformApiError(f"响应不是 JSON：{body[:200]}") from exc

    async def _api(
        self,
        context: BrowserContext,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        xsrf = await self.cookie_value(context, "_xsrf")
        headers = {
            "content-type": "application/json",
            "x-xsrftoken": xsrf or "",
            "x-requested-with": "fetch",
            "origin": "https://zhuanlan.zhihu.com",
            "referer": WRITE_URL,
        }
        resp = await context.request.fetch(
            url,
            method=method,
            headers=headers,
            data=json.dumps(payload or {}, ensure_ascii=False).encode("utf-8"),
            timeout=60_000,
        )
        body = await resp.text()
        if not resp.ok:
            raise PlatformApiError(f"{method} {url} 返回 {resp.status}：{body[:200]}")
        try:
            return json.loads(body) if body else {}
        except json.JSONDecodeError as exc:
            raise PlatformApiError(f"响应不是 JSON：{body[:200]}") from exc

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

        # http://127.0.0.1:8000/uploads/xxx → /uploads/xxx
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
            if _is_zhihu_cdn(value):
                return None
            try:
                resp = await context.request.get(value, timeout=60_000)
                if not resp.ok:
                    logger.warning(
                        f"[知乎] 下载图片失败 HTTP {resp.status}：{value[:120]}"
                    )
                    return None
                data = await resp.body()
                mime = resp.headers.get("content-type", "").split(";")[0].strip()
                if not mime or not mime.startswith("image/"):
                    mime = _sniff_image(data)[1]
                return data, mime
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[知乎] 下载图片异常 {value[:120]}：{exc}")
                return None

        name = value.rsplit("/", 1)[-1]
        local2 = local_upload_path(f"/uploads/{name}")
        if local2 is not None:
            data = local2.read_bytes()
            mime = mimetypes.guess_type(local2.name)[0] or _sniff_image(data)[1]
            return data, mime
        return None

    async def _oss_put(
        self,
        context: BrowserContext,
        *,
        object_key: str,
        data: bytes,
        content_type: str,
        access_id: str,
        access_key: str,
        security_token: str,
    ) -> None:
        """阿里云 OSS V1 签名 PUT（知乎图床 STS）。"""
        date = formatdate(usegmt=True)
        resource = f"/{OSS_BUCKET}/{object_key}"
        canonical_headers = f"x-oss-security-token:{security_token}\n"
        string_to_sign = (
            f"PUT\n\n{content_type}\n{date}\n{canonical_headers}{resource}"
        )
        signature = base64.b64encode(
            hmac.new(
                access_key.encode("utf-8"),
                string_to_sign.encode("utf-8"),
                hashlib.sha1,
            ).digest()
        ).decode("utf-8")
        url = f"{OSS_ENDPOINT}/{quote(object_key, safe='/')}"
        resp = await context.request.fetch(
            url,
            method="PUT",
            headers={
                "Content-Type": content_type,
                "Date": date,
                "x-oss-security-token": security_token,
                "Authorization": f"OSS {access_id}:{signature}",
            },
            data=data,
            timeout=120_000,
        )
        if not resp.ok:
            body = await resp.text()
            raise PlatformApiError(f"OSS 上传失败 HTTP {resp.status}：{body[:200]}")

    async def _upload_image_bytes(
        self, context: BrowserContext, data: bytes, mime: str
    ) -> str:
        """上传图片字节到知乎图床，返回 pic*.zhimg.com URL。"""
        ext, sniffed = _sniff_image(data)
        mime = sniffed or mime or "image/jpeg"
        digest = hashlib.md5(data).hexdigest()
        xsrf = await self.cookie_value(context, "_xsrf")
        headers = {
            "content-type": "application/json",
            "x-xsrftoken": xsrf or "",
            "x-requested-with": "fetch",
            "origin": "https://zhuanlan.zhihu.com",
            "referer": WRITE_URL,
        }
        prefetch = await context.request.post(
            IMAGE_UPLOAD_API,
            headers=headers,
            data=json.dumps(
                {"image_hash": digest, "source": "article"},
                ensure_ascii=False,
            ).encode("utf-8"),
            timeout=60_000,
        )
        text = await prefetch.text()
        if not prefetch.ok:
            raise PlatformApiError(
                f"预取上传凭证失败 HTTP {prefetch.status}：{text[:200]}"
            )
        body = json.loads(text) if text else {}
        upload_file = body.get("upload_file") or {}
        upload_token = body.get("upload_token") or {}
        object_key = str(upload_file.get("object_key") or f"v2-{digest}").strip()
        if upload_token:
            access_id = str(upload_token.get("access_id") or "")
            access_key = str(upload_token.get("access_key") or "")
            security_token = str(upload_token.get("access_token") or "")
            if not (access_id and access_key and security_token):
                raise PlatformApiError(f"上传凭证不完整：{str(body)[:200]}")
            await self._oss_put(
                context,
                object_key=object_key,
                data=data,
                content_type=mime,
                access_id=access_id,
                access_key=access_key,
                security_token=security_token,
            )
        if Path(object_key).suffix:
            return f"{IMAGE_HOST}/{object_key}"
        return f"{IMAGE_HOST}/{object_key}.{ext}"

    async def _ensure_zhihu_image_url(
        self,
        context: BrowserContext,
        src: str,
        *,
        cache: dict[str, str],
    ) -> str | None:
        """本地/外链图上传到知乎 CDN；已是 CDN 则原样返回。"""
        value = (src or "").strip()
        if not value:
            return None
        if value in cache:
            return cache[value]
        if _is_zhihu_cdn(value):
            cache[value] = value
            return value
        loaded = await self._load_image_bytes(context, value)
        if loaded is None:
            logger.warning(f"[知乎] 无法读取图片，跳过：{value[:120]}")
            return None
        data, mime = loaded
        url = await self._upload_image_bytes(context, data, mime)
        cache[value] = url
        logger.info(f"[知乎] 图片已上传图床：{value[:60]} -> {url}")
        return url

    async def _rewrite_content_images(
        self,
        context: BrowserContext,
        html: str,
        result: PublishResult,
    ) -> str:
        """把正文 <img src> 换成知乎图床地址；本地 /uploads 不换会直接被知乎丢掉。"""
        rewritten = html or ""
        srcs = _IMG_SRC_RE.findall(rewritten)
        if not srcs:
            return rewritten
        cache: dict[str, str] = {}
        ok = 0
        fail = 0
        for src in srcs:
            try:
                zhihu_url = await self._ensure_zhihu_image_url(
                    context, src, cache=cache
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[知乎] 正文图上传失败 {src[:80]}：{exc}")
                zhihu_url = None
            if not zhihu_url:
                fail += 1
                continue
            ok += 1
            rewritten = rewritten.replace(f'src="{src}"', f'src="{zhihu_url}"')
            rewritten = rewritten.replace(f"src='{src}'", f"src='{zhihu_url}'")
        result.log(f"正文图片处理：成功 {ok}，失败/跳过 {fail}")
        return rewritten

    async def _ensure_cover_url(
        self, ctx: PublishContext, context: BrowserContext, result: PublishResult
    ) -> str:
        """可选封面：已是知乎 CDN 则原样用；本地/外链则上传图床。失败只打日志，不阻断发文。"""
        cover = resolve_cover(ctx)
        if not cover:
            return ""
        try:
            url = await self._ensure_zhihu_image_url(context, cover, cache={})
            if url:
                result.log(f"封面已就绪：{url}")
                return url
            result.log(f"封面无法读取，已跳过：{cover[:120]}")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[知乎] 封面上传失败，跳过封面：{exc}")
            result.log(f"封面上传失败，已跳过：{exc}")
        return ""

    async def _resolve_topics(
        self, context: BrowserContext, names: list[str], result: PublishResult
    ) -> list[dict[str, Any]]:
        resolved: list[dict[str, Any]] = []
        for name in names:
            try:
                url = (
                    f"{TOPIC_AUTOCOMPLETE}?token={quote(name)}"
                    f"&max_matches=5&use_similar=0"
                )
                xsrf = await self.cookie_value(context, "_xsrf")
                resp = await context.request.get(
                    url,
                    headers={
                        "x-xsrftoken": xsrf or "",
                        "x-requested-with": "fetch",
                        "referer": WRITE_URL,
                    },
                    timeout=30_000,
                )
                text = await resp.text()
                if not resp.ok:
                    result.log(f"话题「{name}」搜索失败 HTTP {resp.status}")
                    continue
                data = json.loads(text) if text else []
                if isinstance(data, list):
                    items = data
                elif isinstance(data, dict):
                    items = (
                        data.get("payload")
                        or data.get("data")
                        or data.get("topics")
                        or []
                    )
                else:
                    items = []
                picked: dict[str, Any] | None = None
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    item_name = str(item.get("name") or item.get("title") or "")
                    item_id = item.get("id") or item.get("url_token")
                    if not item_id:
                        continue
                    if item_name == name or not picked:
                        picked = {"id": item_id, "name": item_name or name}
                        if item_name == name:
                            break
                if picked:
                    resolved.append(picked)
                    result.log(f"话题已匹配：{picked['name']}（id={picked['id']}）")
                else:
                    result.log(f"未找到话题「{name}」，已跳过")
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[知乎] 搜索话题失败 name={name}: {exc}")
                result.log(f"话题「{name}」搜索异常：{exc}")
        return resolved

    async def _bind_topics(
        self,
        context: BrowserContext,
        article_id: Any,
        topics: list[dict[str, Any]],
        result: PublishResult,
    ) -> None:
        for topic in topics:
            topic_id = topic.get("id")
            if topic_id is None:
                continue
            last_err = ""
            for payload in ({"id": topic_id}, {"topic_id": topic_id}):
                try:
                    await self._api(
                        context,
                        "POST",
                        f"{API_ROOT}/{article_id}/topics",
                        payload,
                    )
                    result.log(f"已绑定话题：{topic.get('name') or topic_id}")
                    last_err = ""
                    break
                except PlatformApiError as exc:
                    last_err = str(exc)
            if last_err:
                result.log(f"绑定话题失败（{topic.get('name')}）：{last_err[:160]}")

    # ---------------- 投递 ----------------

    async def publish_via_api(
        self, ctx: PublishContext, context: BrowserContext, page: Page
    ) -> PublishResult:
        title = ctx.payload["title"]
        content = ctx.payload["content"]
        result = PublishResult(success=False)

        draft = await self._api(context, "POST", f"{API_ROOT}/drafts", {"title": title})
        article_id = draft.get("id")
        if not article_id:
            raise PlatformApiError(f"建草稿没拿到文章 ID：{str(draft)[:200]}")
        result.log(f"已创建草稿 id={article_id}")

        content = await self._rewrite_content_images(context, content, result)
        cover = await self._ensure_cover_url(ctx, context, result)
        topic_names = _parse_topic_names(ctx)
        topics = (
            await self._resolve_topics(context, topic_names, result)
            if topic_names
            else []
        )

        body: dict[str, Any] = {
            "title": title,
            "content": content,
            "table_of_contents": False,
            "delta_time": 30,
            "can_reward": False,
            "isTitleImageFullScreen": False,
        }
        if cover:
            body["titleImage"] = cover
            result.log(f"已设置封面图：{cover}")
        column_id = str(ctx.option("column_id") or "").strip()
        if column_id:
            body["column"] = column_id
        await self._api(context, "PATCH", f"{API_ROOT}/{article_id}/draft", body)
        result.log(f"已写入正文 {len(content)} 字符")

        if topics:
            await self._bind_topics(context, article_id, topics, result)

        if ctx.as_draft():
            result.success = True
            result.url = f"https://zhuanlan.zhihu.com/p/{article_id}/edit"
            result.message = "已存为知乎草稿，去知乎后台确认后手动发布"
            result.detail = {
                "article_id": article_id,
                "mode": "draft",
                "cover": cover,
                "topics": topics,
            }
            return result

        publish_body: dict[str, Any] = {
            "reason": "",
            "commentPermission": ctx.option("comment_permission", "anyone"),
            "isTitleImageFullScreen": False,
            "tableOfContents": False,
            "column": column_id or None,
        }
        if cover:
            publish_body["titleImage"] = cover
        try:
            published = await self._api(
                context, "PUT", f"{API_ROOT}/{article_id}/publish", publish_body
            )
        except PlatformApiError:
            published = await self._api(
                context, "POST", f"{API_ROOT}/{article_id}/publish", publish_body
            )
        result.success = True
        result.url = (
            (published.get("url") if isinstance(published, dict) else None)
            or f"https://zhuanlan.zhihu.com/p/{article_id}"
        )
        result.message = "已发布到知乎"
        result.detail = {
            "article_id": article_id,
            "mode": "publish",
            "cover": cover,
            "topics": topics,
        }
        return result

    async def publish_via_dom(
        self, ctx: PublishContext, context: BrowserContext, page: Page
    ) -> PublishResult:
        """回落：直接开写作页操作编辑器。知乎的编辑器能解析粘贴进来的 HTML。"""
        result = PublishResult(success=False)
        content = await self._rewrite_content_images(
            context, str(ctx.payload.get("content") or ""), result
        )
        await page.goto(WRITE_URL, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3000)

        await page.fill("textarea[placeholder*='标题']", ctx.payload["title"])
        result.log("已填写标题")

        editor = page.locator(
            "div.public-DraftEditor-content, div[contenteditable='true']"
        ).first
        await editor.click()
        await editor.evaluate(
            """(el, html) => {
                const dt = new DataTransfer();
                dt.setData('text/html', html);
                dt.setData('text/plain', el.innerText || '');
                el.dispatchEvent(new ClipboardEvent('paste', {
                    clipboardData: dt, bubbles: true, cancelable: true,
                }));
            }""",
            content,
        )
        await page.wait_for_timeout(5000)
        result.log("已粘贴正文，等待自动存草稿")

        await self._dom_set_cover(ctx, page, result)
        await self._dom_set_topics(ctx, page, result)

        article_id = ""
        if "/p/" in page.url:
            article_id = page.url.split("/p/")[1].split("/")[0]

        if ctx.as_draft():
            result.success = True
            result.url = page.url
            result.message = "已存为知乎草稿（页面操作方式）"
            result.detail = {"article_id": article_id, "mode": "draft"}
            return result

        await page.click("button:has-text('发布')", timeout=15_000)
        await page.wait_for_timeout(5000)
        result.success = True
        result.url = (
            f"https://zhuanlan.zhihu.com/p/{article_id}" if article_id else page.url
        )
        result.message = "已发布到知乎（页面操作方式）"
        result.detail = {"article_id": article_id, "mode": "publish"}
        logger.info(f"[知乎] 页面操作投递完成 url={result.url}")
        return result

    async def _dom_set_cover(
        self, ctx: PublishContext, page: Page, result: PublishResult
    ) -> None:
        cover = resolve_cover(ctx)
        if not cover:
            return
        local = local_upload_path(cover)
        path: Path | None = local
        if path is None and cover.startswith(("http://", "https://")):
            try:
                resp = await page.context.request.get(cover, timeout=60_000)
                if resp.ok:
                    data = await resp.body()
                    ext, _ = _sniff_image(data)
                    tmp = (
                        BACKEND_DIR
                        / "data"
                        / "uploads"
                        / f"_zhihu_cover_{hashlib.md5(data).hexdigest()[:10]}.{ext}"
                    )
                    tmp.parent.mkdir(parents=True, exist_ok=True)
                    tmp.write_bytes(data)
                    path = tmp
            except Exception as exc:  # noqa: BLE001
                result.log(f"DOM 封面下载失败：{exc}")
                return
        if path is None or not path.is_file():
            result.log(f"DOM 封面跳过（非本地可读路径）：{cover[:120]}")
            return
        try:
            for sel in (
                "button:has-text('添加题图')",
                "button:has-text('题图')",
                "text=添加题图",
                "[class*='TitleImage'] button",
            ):
                btn = page.locator(sel).first
                if await btn.count() and await btn.is_visible():
                    await btn.click(timeout=5_000)
                    await page.wait_for_timeout(500)
                    break
            file_input = page.locator("input[type='file']").first
            await file_input.set_input_files(str(path), timeout=10_000)
            await page.wait_for_timeout(3000)
            result.log(f"已通过页面上传封面：{path.name}")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[知乎] DOM 设置封面失败：{exc}")
            result.log(f"DOM 设置封面失败：{exc}")

    async def _dom_set_topics(
        self, ctx: PublishContext, page: Page, result: PublishResult
    ) -> None:
        names = _parse_topic_names(ctx)
        if not names:
            return
        for name in names[:MAX_TOPICS]:
            try:
                add_btn = page.locator(
                    "button:has-text('添加话题'), text=添加话题"
                ).first
                await add_btn.click(timeout=8_000)
                await page.wait_for_timeout(400)
                topic_input = page.locator(
                    "input[placeholder*='话题'], input[placeholder*='搜索'], "
                    ".Popover input, [class*='Topic'] input"
                ).last
                await topic_input.fill(name, timeout=8_000)
                await page.wait_for_timeout(1200)
                option = page.locator(
                    f"[role='option']:has-text('{name}'), "
                    f".Menu-item:has-text('{name}'), "
                    f"button:has-text('{name}'), "
                    f"div[class*='option']:has-text('{name}')"
                ).first
                if await option.count():
                    await option.click(timeout=5_000)
                else:
                    await topic_input.press("Enter")
                await page.wait_for_timeout(600)
                result.log(f"已添加话题：{name}")
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[知乎] DOM 添加话题失败 name={name}: {exc}")
                result.log(f"添加话题「{name}」失败：{exc}")
