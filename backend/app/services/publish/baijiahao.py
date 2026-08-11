"""百家号发布器。

登录走百度通行证，发文走 baijiahao.baidu.com/pcui/article 这套后台接口。
和另外两家不同的是，百家号的接口要带一个页面里下发的 token，
拿不到就没法调——这时直接抛错回落到页面操作，不做无谓重试。

个人号标题限 30 字，正文只接受很少几种标签，超出的会被静默吞掉，
所以 HTML 转换按 BAIJIAHAO_PROFILE 做了比较狠的降级。
"""

from __future__ import annotations

import json
from typing import Any

from playwright.async_api import BrowserContext, Page

from app.core.logging import logger
from app.models.enums import PublishPlatform
from app.schemas.publish import CredentialField
from app.services.publish.base import PublishContext, PublishResult
from app.services.publish.browser import BrowserPublisher, PlatformApiError
from app.services.publish.html import BAIJIAHAO_PROFILE, make_summary
from app.services.publish.link_fetch import append_public_link
from app.services.publish.media import option_list, resolve_cover

BUILDER_HOME = "https://baijiahao.baidu.com/"
EDITOR_URL = "https://baijiahao.baidu.com/builder/rc/edit?type=news"
APPINFO_API = "https://baijiahao.baidu.com/builder/app/appinfo"
SAVE_API = "https://baijiahao.baidu.com/pcui/article/save"
PUBLISH_API = "https://baijiahao.baidu.com/pcui/article/publish"
ARTICLE_LIST_API = "https://baijiahao.baidu.com/pcui/article/lists"


class BaijiahaoPublisher(BrowserPublisher):
    platform = PublishPlatform.BAIJIAHAO
    name = "百家号"
    implemented = True
    max_title_length = 30
    supports_markdown = False
    supports_cover = True
    supports_tags = True
    supports_schedule = True
    notes = (
        "登录走百度通行证，入口 https://baijiahao.baidu.com/；"
        "封面图必填；智能创作与创作声明可多选或全不选。"
        "标题限 30 字，正文只支持基础标签。"
    )

    login_url = BUILDER_HOME
    home_url = BUILDER_HOME
    content_list_urls = ("https://baijiahao.baidu.com/builder/rc/content?type=news",)
    published_link_patterns = (
        r"baijiahao\.baidu\.com/s\?id=",
        r"mbd\.baidu\.com/newspage/data/",
    )
    published_list_tab_selectors = (
        "text=已发布",
        "text=发布成功",
        ".tabs-item:has-text('已发布')",
    )
    html_profile = BAIJIAHAO_PROFILE

    def option_fields(self) -> list[CredentialField]:
        return [
            self.publish_mode_field(),
            CredentialField(
                key="cover_layout",
                label="封面类型",
                type="select",
                default="one",
                required=True,
                options=[
                    {"label": "单图", "value": "one"},
                    {"label": "三图", "value": "three"},
                ],
                help_text="与百家号后台「设置封面」一致；当前先上传主封面图。",
            ),
            CredentialField(
                key="cover_image",
                label="封面图",
                type="image",
                required=True,
                help_text="必填。优质封面更利于获得流量。",
            ),
            CredentialField(
                key="smart_creation",
                label="智能创作",
                type="checkboxes",
                default=[],
                options=[
                    {"label": "自动生成播客", "value": "auto_podcast"},
                    {"label": "图文转动态", "value": "to_dynamic"},
                ],
                help_text="可多选，也可都不选。",
            ),
            CredentialField(
                key="creation_declaration",
                label="创作声明",
                type="checkboxes",
                default=[],
                options=[
                    {"label": "采用AI生成内容", "value": "ai_content"},
                    {"label": "来源说明", "value": "source_note"},
                ],
                help_text="可多选，也可都不选。",
            ),
        ]

    def validate(self, ctx: PublishContext) -> list[str]:
        missing = super().validate(ctx)
        if not resolve_cover(ctx):
            missing.append("百家号封面图必填，请上传封面")
        return missing

    # ---------------- 登录 ----------------

    # 百度默认落在短信登录
    password_tab_selectors = (
        "p.tang-pass-footerBarULogin",
        "text=用户名登录",
        "text=账号密码登录",
        "text=密码登录",
    )
    username_selector = "input[name='userName']"
    password_selector = "input[name='password']"
    submit_selectors = (
        "input[type='submit']",
        "input.pass-button-submit",
        "text=登录",
    )

    async def detect_login(self, context: BrowserContext, page: Page) -> bool:
        # BDUSS 是百度通行证的登录凭证
        return bool(await self.cookie_value(context, "BDUSS"))

    async def fill_login_form(self, page: Page, username: str, password: str) -> None:
        """先打开百家号首页；若页面上还没有账密框，再点「登录」唤起表单。"""
        # 首页未登录时通常只有入口按钮，点开后才出现通行证表单（可能是弹层或跳转）
        try:
            already = await page.locator(self.username_selector).first.is_visible(
                timeout=2000
            )
        except Exception:  # noqa: BLE001
            already = False

        if not already:
            for selector in (
                "a:has-text('登录')",
                "button:has-text('登录')",
                "text=登录",
                "text=立即登录",
            ):
                try:
                    entry = page.locator(selector).first
                    if await entry.is_visible(timeout=2000):
                        await entry.click()
                        await page.wait_for_timeout(2000)
                        break
                except Exception:  # noqa: BLE001
                    continue

        await super().fill_login_form(page, username, password)

    async def fetch_published_links(self, ctx: PublishContext) -> list[dict[str, str]]:
        """从百家号内容管理 API 抓取已发布文章（status=publish）。"""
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
                            "currentPage": str(page_no),
                            "pageSize": "50",
                            "search": "",
                            "type": "news",
                            "collection": "",
                            "dynamic": "0",
                        },
                        headers={"referer": self.home_url},
                        timeout=60_000,
                    )
                    if not resp.ok:
                        break
                    body = await resp.json()
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"[{key}] 抓取百家号文章列表失败 page={page_no}: {exc}")
                    break

                if body.get("errno") not in (0, None):
                    break

                items = (body.get("data") or {}).get("list") or []
                if not items:
                    break

                for item in items:
                    if not isinstance(item, dict):
                        continue
                    status = str(item.get("status") or "").lower()
                    if status and status not in {"publish", "published"}:
                        continue
                    url = str(item.get("url") or "").strip()
                    append_public_link(
                        collected,
                        seen,
                        url=url,
                        title=str(item.get("title") or ""),
                        patterns=patterns,
                    )

                total_page = int(((body.get("data") or {}).get("page") or {}).get("totalPage") or page_no)
                if page_no >= total_page:
                    break
                page_no += 1

        logger.info(f"[{key}] 抓取已发链接 {len(collected)} 条（内容管理-已发布）")
        return collected

    # ---------------- 投递 ----------------

    async def _fetch_token(self, context: BrowserContext, page: Page) -> str:
        """百家号的写接口要带页面下发的 token，从几个已知位置依次找。"""
        try:
            resp = await context.request.get(APPINFO_API, timeout=30_000)
            if resp.ok:
                data = await resp.json()
                token = ((data or {}).get("data") or {}).get("token")
                if token:
                    return str(token)
        except Exception as exc:  # noqa: BLE001 换下一种方式找
            logger.debug(f"[百家号] appinfo 取 token 失败: {exc}")

        try:
            token = await page.evaluate(
                """() => {
                    const w = window;
                    return (w.__pageData__ && w.__pageData__.token)
                        || (w.PAGE_DATA && w.PAGE_DATA.token)
                        || (w.__BJH__ && w.__BJH__.token)
                        || '';
                }"""
            )
            if token:
                return str(token)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"[百家号] 页面变量取 token 失败: {exc}")

        return ""

    async def _post(
        self, context: BrowserContext, url: str, form: dict[str, str]
    ) -> dict[str, Any]:
        resp = await context.request.post(
            url,
            form=form,
            headers={"origin": "https://baijiahao.baidu.com", "referer": EDITOR_URL},
            timeout=60_000,
        )
        if not resp.ok:
            raise PlatformApiError(f"{url} 返回 HTTP {resp.status}")
        text = await resp.text()
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise PlatformApiError(f"响应不是 JSON：{text[:200]}") from exc
        if data.get("errno") not in (0, None):
            raise PlatformApiError(
                f"百家号接口返回 errno={data.get('errno')}：{data.get('errmsg')}"
            )
        return data.get("data") or {}

    async def publish_via_api(
        self, ctx: PublishContext, context: BrowserContext, page: Page
    ) -> PublishResult:
        result = PublishResult(success=False)

        await page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3000)

        token = await self._fetch_token(context, page)
        if not token:
            raise PlatformApiError("拿不到百家号接口 token")
        result.log("已获取接口 token")

        content = ctx.payload["content"]
        cover = resolve_cover(ctx)
        smart = option_list(ctx, "smart_creation")
        declarations = option_list(ctx, "creation_declaration")
        form = {
            "type": "news",
            "title": ctx.payload["title"],
            "content": content,
            "abstract": ctx.summary or make_summary(content, 80),
            "source_reprinted_allowed": "0",
            "isBeautify": "false",
            "usingImgFilter": "false",
            "cover_layout": str(ctx.option("cover_layout", "one")),
            # 本地上传地址会在页面操作回落里再传；接口侧先带上远程/相对路径
            "cover_images": cover,
            "subtitle": "",
            "is_original": "0",
            "ai_created": "1" if "ai_content" in declarations else "0",
            "source_declare": "1" if "source_note" in declarations else "0",
            "auto_podcast": "1" if "auto_podcast" in smart else "0",
            "to_dynamic": "1" if "to_dynamic" in smart else "0",
            "token": token,
        }
        result.log(f"封面={cover or '无'} 智能创作={smart or '无'} 创作声明={declarations or '无'}")

        url = SAVE_API if ctx.as_draft() else PUBLISH_API
        data = await self._post(context, url, form)
        article_id = data.get("article_id") or data.get("id") or ""

        result.success = True
        if ctx.as_draft():
            result.url = f"{EDITOR_URL}&article_id={article_id}" if article_id else EDITOR_URL
            result.message = "已存为百家号草稿，去创作后台确认后手动发布"
        else:
            result.url = data.get("url") or BUILDER_HOME
            result.message = "已提交到百家号，需等待平台审核"
        result.detail = {
            "article_id": article_id,
            "mode": "draft" if ctx.as_draft() else "publish",
        }
        return result

    async def publish_via_dom(
        self, ctx: PublishContext, context: BrowserContext, page: Page
    ) -> PublishResult:
        result = PublishResult(success=False)
        if not page.url.startswith(EDITOR_URL.split("?")[0]):
            await page.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(4000)

        await page.locator(
            "textarea[placeholder*='标题'], input[placeholder*='标题']"
        ).first.fill(ctx.payload["title"], timeout=20_000)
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
            ctx.payload["content"],
        )
        await page.wait_for_timeout(4000)
        result.log("已粘贴正文")

        button_text = "存草稿" if ctx.as_draft() else "发布"
        await page.locator(f"button:has-text('{button_text}')").first.click(
            timeout=20_000
        )
        await page.wait_for_timeout(5000)

        result.success = True
        result.url = page.url
        result.message = f"已通过页面操作{button_text}"
        result.detail = {"mode": "draft" if ctx.as_draft() else "publish"}
        logger.info(f"[百家号] 页面操作投递完成 url={page.url}")
        return result
