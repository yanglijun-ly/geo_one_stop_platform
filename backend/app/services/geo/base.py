"""通用 AI 网页版问答抓取器。

各家聊天页的交互流程高度一致：找输入框 → 输入 → 发送 → 等生成结束 →
读最后一条回答。差异只在选择器，所以用一个 WebChatChannel 配
channels.yaml 就能覆盖大多数平台；确实特殊的（比如需要额外弹窗确认）
再继承它覆盖对应步骤。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from urllib.parse import urlparse

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page, TimeoutError as PlaywrightTimeout

from app.core.config import BACKEND_DIR
from app.core.logging import logger
from app.services.geo.browser import channel_page
from app.services.geo.citations import enrich_citations, normalize_citation_url
from app.services.geo.config import ChannelSpec

SCREENSHOT_DIR = BACKEND_DIR / "data" / "screenshots"


@dataclass
class AskResult:
    success: bool
    answer: str = ""
    citations: list[dict[str, Any]] = field(default_factory=list)
    latency_ms: int = 0
    error: str = ""
    screenshot: str = ""
    # False 表示没点到「新对话」，结果可能受旧会话影响，前端会标红提示
    new_chat_ok: bool = True


@dataclass
class LoginState:
    logged_in: bool
    message: str = ""


class HumanVerificationRequired(Exception):
    """页面出现人机验证，需要切换有头浏览器由人工完成。"""

    def __init__(self, url: str = "") -> None:
        self.url = url
        super().__init__("human verification required")


class WebChatChannel:
    """基于 Playwright 的通用网页版 AI 问答通道。"""

    def __init__(
        self, spec: ChannelSpec, *, profile_key: str | None = None
    ) -> None:
        self.spec = spec
        # 多租户：浏览器登录态目录按用户隔离；未传时回退到 channel 名
        self.profile_key = profile_key or spec.channel
        self._api_citation_buffer: list[dict[str, str]] = []

    @property
    def channel(self) -> str:
        return self.spec.channel

    @property
    def name(self) -> str:
        return self.spec.name

    # ---------------- 页面步骤 ----------------
    async def _goto(self, page: Page) -> None:
        await page.goto(
            self.spec.entry_url,
            wait_until="domcontentloaded",
            timeout=max(self.spec.ready_timeout_ms, 60_000),
        )
        await page.wait_for_timeout(2000)
        await self._dismiss_overlays(page)

    def _overlay_dismiss_selectors(self) -> list[str]:
        """关闭广告/引导弹层，避免挡住输入框。"""
        configured = self.spec.extra.get("dismiss_selectors") or []
        if isinstance(configured, str):
            configured = [configured]
        defaults = [
            "[role='dialog'][data-state='open'] [data-slot='dialog-close']",
            "[role='dialog'][data-state='open'] button[aria-label*='关闭']",
            "[role='dialog'][data-state='open'] button[aria-label*='Close']",
            "[role='dialog'][data-state='open'] button:has-text('知道了')",
            "[role='dialog'][data-state='open'] button:has-text('跳过')",
            "[role='dialog'][data-state='open'] button:has-text('暂不')",
            "[role='dialog'][data-state='open'] button:has-text('以后再说')",
            ".semi-modal-wrap:visible .semi-modal-close",
            ".semi-modal-wrap:visible button.semi-button-close",
            ".semi-modal-wrap:visible button:has-text('知道了')",
            ".semi-modal-wrap:visible button:has-text('关闭')",
        ]
        seen: set[str] = set()
        merged: list[str] = []
        for item in [*configured, *defaults]:
            value = str(item or "").strip()
            if value and value not in seen:
                seen.add(value)
                merged.append(value)
        return merged

    async def _blocking_overlay_visible(self, page: Page) -> bool:
        markers = (
            "[role='dialog'][data-state='open']",
            ".semi-modal-wrap:visible",
        )
        for marker in markers:
            if await self._is_visible_now(page, marker):
                return True
        return False

    async def _dismiss_overlays_js(self, page: Page) -> int:
        try:
            return int(
                await page.evaluate(
                    """() => {
                      let closed = 0;
                      const dismissTexts = /知道了|跳过|暂不|关闭|以后|取消|Close/i;
                      for (const dlg of document.querySelectorAll('[role="dialog"][data-state="open"]')) {
                        const closeBtn = dlg.querySelector(
                          '[data-slot="dialog-close"], button[aria-label*="关闭"], button[aria-label*="Close"]'
                        );
                        if (closeBtn) { closeBtn.click(); closed++; continue; }
                        for (const btn of dlg.querySelectorAll('button')) {
                          const text = (btn.innerText || btn.textContent || '').trim();
                          if (dismissTexts.test(text)) { btn.click(); closed++; break; }
                        }
                      }
                      for (const wrap of document.querySelectorAll('.semi-modal-wrap')) {
                        const style = window.getComputedStyle(wrap);
                        if (style.display === 'none' || style.visibility === 'hidden') continue;
                        const closeBtn = wrap.querySelector('.semi-modal-close, button.semi-button-close');
                        if (closeBtn) { closeBtn.click(); closed++; continue; }
                        for (const btn of wrap.querySelectorAll('button')) {
                          const text = (btn.innerText || btn.textContent || '').trim();
                          if (dismissTexts.test(text)) { btn.click(); closed++; break; }
                        }
                      }
                      return closed;
                    }"""
                )
            )
        except PlaywrightError:
            return 0

    async def _dismiss_overlays(self, page: Page) -> None:
        """关闭可能挡住输入框的广告/引导弹层。"""
        if not await self._blocking_overlay_visible(page):
            return

        for round_idx in range(4):
            if not await self._blocking_overlay_visible(page):
                return

            dismissed = await self._dismiss_overlays_js(page)
            if dismissed:
                await page.wait_for_timeout(600)
                continue

            for selector in self._overlay_dismiss_selectors():
                try:
                    locator = page.locator(selector).first
                    if await locator.is_visible(timeout=400):
                        await locator.click(timeout=2000)
                        await page.wait_for_timeout(600)
                        dismissed += 1
                        break
                except (PlaywrightError, PlaywrightTimeout):
                    continue

            if dismissed:
                continue

            try:
                await page.keyboard.press("Escape")
            except PlaywrightError:
                pass
            await page.wait_for_timeout(600)

            if round_idx >= 2 and await self._blocking_overlay_visible(page):
                logger.debug(
                    f"[{self.channel}] 弹层仍存在，继续后续步骤（第 {round_idx + 1} 轮）"
                )

    def _human_verify_enabled(self) -> bool:
        return bool(self.spec.extra.get("human_verify_enabled"))

    def _captcha_selectors(self) -> list[str]:
        configured = self.spec.extra.get("captcha_selectors") or []
        if isinstance(configured, str):
            configured = [configured]
        return [str(item).strip() for item in configured if str(item or "").strip()]

    async def _needs_human_verification(self, page: Page) -> bool:
        if not self._captcha_selectors():
            return False
        for selector in self._captcha_selectors():
            if await self._is_visible_now(page, selector):
                return True
        try:
            return bool(
                await page.evaluate(
                    """() => {
                      const text = (document.body?.innerText || '').slice(0, 4000);
                      if (/人机验证|请完成验证|拖动滑块|点击验证|图片验证|安全验证/.test(text)) {
                        return true;
                      }
                      for (const frame of document.querySelectorAll('iframe')) {
                        const src = (frame.getAttribute('src') || '').toLowerCase();
                        if (/captcha|verify|secsdk|security/.test(src)) {
                          const r = frame.getBoundingClientRect();
                          if (r.width > 40 && r.height > 40) return true;
                        }
                      }
                      return false;
                    }"""
                )
            )
        except PlaywrightError:
            return False

    async def _raise_if_human_verification(self, page: Page) -> None:
        if await self._needs_human_verification(page):
            raise HumanVerificationRequired(page.url or self.spec.entry_url)

    async def _assist_human_verification(self, start_url: str) -> bool:
        """有头模式打开页面，等待用户完成人机验证。"""
        wait_seconds = int(self.spec.extra.get("human_verify_wait_seconds") or 300)
        url = (start_url or self.spec.entry_url).strip()
        logger.info(
            f"[{self.channel}] 检测到人机验证，已打开浏览器窗口，请在 {wait_seconds}s 内手动完成"
        )
        async with channel_page(self.profile_key, headless=False) as (_, page):
            await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=max(self.spec.ready_timeout_ms, 60_000),
            )
            await page.wait_for_timeout(2000)
            deadline = time.monotonic() + wait_seconds
            while time.monotonic() < deadline:
                if page.is_closed():
                    break
                try:
                    _ = page.url
                except PlaywrightError:
                    break
                if not await self._needs_human_verification(page):
                    await page.wait_for_timeout(2000)
                    if not await self._needs_human_verification(page):
                        logger.info(f"[{self.channel}] 人机验证已完成，登录态已保存")
                        await page.wait_for_timeout(2000)
                        return True
                await asyncio.sleep(2)
        logger.warning(f"[{self.channel}] 人机验证等待超时")
        return False

    async def _js_login_probe(self, page: Page) -> bool | None:
        """可选：页面内嵌变量判断登录态（如通义 window._USER_）。"""
        script = str(self.spec.extra.get("login_probe_js") or "").strip()
        if not script:
            return None
        try:
            return bool(
                await page.evaluate(
                    f"() => {{ try {{ return Boolean({script}); }} catch (e) {{ return false; }} }}"
                )
            )
        except PlaywrightError:
            return None

    async def _is_visible_now(self, page: Page, selector: str) -> bool:
        """立即检查元素可见性。

        注意：is_visible 的 timeout 参数已被 Playwright 废弃、不会等待，
        所以"等元素出现"必须由调用方轮询实现，不能依赖这里传超时。

        复合选择器（逗号分隔）若混用 css / text= 引擎会整段解析失败；
        失败时改为逐段尝试，避免静默当成「不可见」导致登录误判。
        """
        if not selector:
            return False
        try:
            return await page.locator(selector).first.is_visible()
        except (PlaywrightError, PlaywrightTimeout):
            pass

        for part in (p.strip() for p in selector.split(",")):
            if not part:
                continue
            try:
                if await page.locator(part).first.is_visible():
                    return True
            except (PlaywrightError, PlaywrightTimeout):
                continue
        return False

    def _chat_input_fallbacks(self) -> list[str]:
        """各站改版后旧选择器常失效，用常见聊天输入框兜底。"""
        return [
            self.spec.logged_in_marker,
            self.spec.input,
            "textarea[placeholder*='DeepSeek']",
            "textarea[placeholder*='发送消息']",
            "textarea[placeholder*='发消息']",
            "textarea[placeholder*='Message']",
            "textarea.semi-input-textarea",
            "div.chat-input-editor",
            "div[role='textbox'].chat-input-editor",
            "div[data-testid='msh-chatinput-editor']",
            "div#prompt-textarea",
            "div.ql-editor",
            "div.yc-editor",
            "div[role='textbox']",
            "[data-placeholder*='千问']",
            "[data-placeholder*='向千问']",
        ]

    def _entry_host(self) -> str:
        return (urlparse(self.spec.entry_url).hostname or "").lower()

    def _on_auth_page(self, page: Page) -> bool:
        """URL 仍停在登录/注册页，说明还没进聊天主界面。"""
        url = (page.url or "").lower()
        return any(
            token in url
            for token in ("/sign_in", "/signin", "/sign_up", "/signup", "/login", "/passport")
        )

    def _in_external_login_flow(self, url: str) -> bool:
        """第三方 OAuth / 扫码登录页，等待流程完成，不能强行跳回入口。"""
        lower = (url or "").lower()
        oauth_hosts = (
            "open.weixin.qq.com",
            "wx.qq.com",
            "graph.qq.com",
            "open.qq.com",
            "accounts.google.com",
            "login.live.com",
            "passport.aliyun.com",
            "account.aliyun.com",
            "login.taobao.com",
            "login.alibaba.com",
            "passport.taobao.com",
            "oauth.taobao.com",
            "havanalogin.taobao.com",
            "dingtalk.com",
        )
        return any(host in lower for host in oauth_hosts)

    def _channel_hosts(self) -> set[str]:
        hosts = {self._entry_host()}
        related = self.spec.extra.get("related_hosts") or []
        if isinstance(related, str):
            related = [related]
        for item in related:
            value = str(item or "").strip().lower()
            if value:
                hosts.add(value.lstrip("."))
        return {host for host in hosts if host}

    def _on_channel_site(self, url: str) -> bool:
        """仍在该平台域名下（含 /chat/xxx、/scan 回调等），不算「跑偏」。"""
        current = (urlparse(url).hostname or "").lower()
        if not current:
            return False
        for host in self._channel_hosts():
            if current == host or current.endswith(f".{host}"):
                return True
        return False

    def _should_preserve_current_page(self, page: Page) -> bool:
        """登录等待期间保持当前页，避免打断 OAuth 或站内回调。"""
        url = page.url or ""
        if self._on_auth_page(page):
            return True
        if self._in_external_login_flow(url):
            return True
        if self._on_channel_site(url):
            return True
        return False

    async def _detect_login(self, page: Page, *, wait_ms: int = 8_000) -> LoginState:
        """判断是否已登录。

        判定顺序（负向信号优先）：
        1. 仍在登录/注册 URL，或页面上仍有「登录」入口 → 未登录
           （豆包等站游客态也会露出聊天输入框，不能只看输入框）
        2. 配置的 logged_in_marker / 常见聊天输入框 → 已登录
        3. 超时仍无输入框 → 未登录或选择器失效

        SPA 首屏渲染有延迟，在 wait_ms 内轮询，防止页面还没画完就误判。
        """
        if not self.spec.requires_login:
            return LoginState(True, "该平台无需登录")

        deadline = time.monotonic() + wait_ms / 1000
        login_entry_seen = False
        auth_page_seen = False
        while True:
            if page.is_closed():
                return LoginState(False, "浏览器窗口已关闭")

            on_auth = self._on_auth_page(page)
            if on_auth:
                auth_page_seen = True

            login_entry = bool(
                self.spec.login_marker
                and await self._is_visible_now(page, self.spec.login_marker)
            )
            if login_entry:
                login_entry_seen = True

            js_logged_in = await self._js_login_probe(page)
            if js_logged_in is True:
                return LoginState(True, "已登录")

            # 有登录入口或停在登录页时，即使输入框可见也按未登录处理
            if not on_auth and not login_entry:
                for selector in self._chat_input_fallbacks():
                    if await self._is_visible_now(page, selector):
                        return LoginState(True, "已登录")

            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(0.5)

        if login_entry_seen or auth_page_seen:
            return LoginState(
                False,
                "页面仍显示登录入口，当前为未登录或游客态，请先点「登录」完成验证",
            )
        return LoginState(
            False,
            f"未找到输入框（{page.url}），可能未登录或页面选择器已失效",
        )

    async def _start_new_chat(self, page: Page) -> bool:
        """开新对话，避免上一个问题的上下文影响本次回答。

        返回是否成功点到新对话按钮。失败时沿用旧会话，由上层标红提示。
        """
        optional = bool(self.spec.extra.get("new_chat_optional"))
        if not self.spec.new_chat:
            return optional
        try:
            locator = page.locator(self.spec.new_chat).first
            if await locator.is_visible(timeout=3000):
                await locator.click()
                await page.wait_for_timeout(1500)
                return True
            logger.warning(f"[{self.channel}] 新对话按钮不可见，沿用当前会话")
            return optional
        except (PlaywrightError, PlaywrightTimeout):
            logger.warning(f"[{self.channel}] 未能开启新对话，沿用当前会话")
            return optional

    async def _enable_web_search(self, page: Page) -> None:
        """尽量打开联网检索。GEO 观测的前提是 AI 真的去搜了网。"""
        if not self.spec.web_search_toggle:
            return
        try:
            locator = page.locator(self.spec.web_search_toggle).first
            if await locator.is_visible(timeout=3000):
                # 已经是开启状态就别再点，否则会关掉
                state = (await locator.get_attribute("aria-checked")) or ""
                pressed = (await locator.get_attribute("aria-pressed")) or ""
                if "true" not in (state + pressed).lower():
                    await locator.click()
                    await page.wait_for_timeout(800)
        except (PlaywrightError, PlaywrightTimeout):
            logger.debug(f"[{self.channel}] 联网开关不可用，按平台默认行为继续")

    async def _resolve_input_selector(self, page: Page) -> str:
        """配置选择器失效时，回退到仍可见的聊天输入框。"""
        for selector in self._chat_input_fallbacks():
            if await self._is_visible_now(page, selector):
                return selector
        return self.spec.input

    async def _fill_and_send(self, page: Page, question: str) -> None:
        await self._dismiss_overlays(page)
        selector = await self._resolve_input_selector(page)
        locator = page.locator(selector).first
        await locator.wait_for(state="visible", timeout=self.spec.ready_timeout_ms)
        try:
            await locator.click(timeout=5000)
        except (PlaywrightError, PlaywrightTimeout):
            await self._dismiss_overlays(page)
            await locator.click(timeout=self.spec.ready_timeout_ms)

        # 有的站点输入框是 contenteditable div，fill 无效，得走键盘输入
        tag = (await locator.evaluate("el => el.tagName")).lower()
        if tag in ("textarea", "input"):
            await locator.fill(question)
        else:
            await page.keyboard.insert_text(question)
        send_delay_ms = int(self.spec.extra.get("send_delay_ms") or 500)
        await page.wait_for_timeout(send_delay_ms)

        if self.spec.send_button:
            try:
                button = page.locator(self.spec.send_button).first
                if await button.is_visible(timeout=3000):
                    await button.click()
                    return
            except (PlaywrightError, PlaywrightTimeout):
                logger.debug(f"[{self.channel}] 发送按钮不可用，改用回车发送")
        await page.keyboard.press("Enter")

    async def _read_answer(self, page: Page) -> str:
        if not self.spec.answer_blocks:
            return ""
        try:
            blocks = page.locator(self.spec.answer_blocks)
            count = await blocks.count()
            if count == 0:
                return ""
            # 从后往前找，跳过用户发送气泡（豆包等站 md-box-root 也会短暂出现提问文案）
            for i in range(count - 1, -1, -1):
                block = blocks.nth(i)
                is_user_bubble = await block.evaluate(
                    """el => {
                      const cls = (el.className || '').toString();
                      if (/send-msg-bubble|send_msg_bubble/i.test(cls)) return true;
                      return !!el.closest('[class*="send-msg-bubble"], [class*="send_msg_bubble"]');
                    }"""
                )
                if is_user_bubble:
                    continue
                text = (await block.inner_text()).strip()
                if text:
                    return text
            return ""
        except PlaywrightError:
            return ""

    async def _is_generating(self, page: Page) -> bool:
        if not self.spec.generating_marker:
            return False
        try:
            return await page.locator(self.spec.generating_marker).first.is_visible(
                timeout=1000
            )
        except (PlaywrightError, PlaywrightTimeout):
            return False

    async def _wait_answer(
        self, page: Page, *, timeout_s: int, idle_settle_ms: int
    ) -> str:
        """轮询回答文本，连续 idle_settle_ms 没变化就认为生成结束。

        比只依赖"停止生成"按钮更稳：那个按钮的选择器最容易随改版失效。
        """
        deadline = time.monotonic() + timeout_s
        last_text = ""
        stable_since: float | None = None
        poll_interval = 0.8

        while time.monotonic() < deadline:
            await asyncio.sleep(poll_interval)
            await self._raise_if_human_verification(page)
            text = await self._read_answer(page)

            if text and text == last_text:
                if stable_since is None:
                    stable_since = time.monotonic()
                elif (time.monotonic() - stable_since) * 1000 >= idle_settle_ms:
                    if not await self._is_generating(page):
                        return text
            else:
                stable_since = None
                last_text = text

        return last_text

    async def _last_answer_block(self, page: Page):
        """定位最后一条 AI 回答气泡，引用只从这里读取。"""
        if not self.spec.answer_blocks:
            return None
        try:
            blocks = page.locator(self.spec.answer_blocks)
            count = await blocks.count()
            if count == 0:
                return None
            for i in range(count - 1, -1, -1):
                block = blocks.nth(i)
                is_user_bubble = await block.evaluate(
                    """el => {
                      const cls = (el.className || '').toString();
                      if (/send-msg-bubble|send_msg_bubble/i.test(cls)) return true;
                      return !!el.closest('[class*="send-msg-bubble"], [class*="send_msg_bubble"]');
                    }"""
                )
                if not is_user_bubble:
                    return block
            return blocks.nth(count - 1)
        except PlaywrightError:
            return None

    def _citation_link_selectors(self) -> list[str]:
        raw = (self.spec.citation_links or "").strip()
        if not raw:
            return []
        return [part.strip() for part in raw.split(",") if part.strip()]

    def _citation_panel_toggles(self) -> list[str]:
        configured = self.spec.extra.get("citation_panel_toggle") or []
        if isinstance(configured, str):
            configured = [configured]
        generic = (
            "text=/\\d+\\s*篇/",
            "text=/\\d+\\s*个?(参考|来源|网页|资料|搜索)/",
            "[class*='reference-wrap']",
            "[class*='reference'] [role='button']",
            "[data-testid*='reference']",
        )
        toggles = [str(item).strip() for item in configured if str(item or "").strip()]
        for item in generic:
            if item not in toggles:
                toggles.append(item)
        return toggles

    def _citation_api_url_markers(self) -> tuple[str, ...]:
        configured = self.spec.extra.get("citation_api_markers") or []
        if isinstance(configured, str):
            configured = [configured]
        defaults = {
            "yuanbao": ("yuanbao.tencent.com/api/",),
            "tongyi": ("qianwen.com/api/", "chat-side.qianwen.com"),
            "doubao": ("doubao.com/api/",),
            "kimi": ("kimi.com/api/", "moonshot.cn/api/"),
        }.get(self.channel, ())
        merged: list[str] = []
        seen: set[str] = set()
        for item in [*configured, *defaults]:
            value = str(item or "").strip()
            if value and value not in seen:
                seen.add(value)
                merged.append(value)
        return tuple(merged)

    def _decode_json_url(self, raw: str) -> str:
        value = (raw or "").strip()
        if not value:
            return ""
        try:
            return str(json.loads(f'"{value}"'))
        except json.JSONDecodeError:
            return value.replace("\\u0026", "&").replace("\\/", "/")

    def _parse_api_citations(self, text: str) -> None:
        if not text:
            return
        pattern = re.compile(
            r'"(?:url|link|href|jumpUrl|sourceUrl|webUrl)"\s*:\s*"(https?://[^"\\]+(?:\\.[^"\\]*)*)"',
            re.IGNORECASE,
        )
        for match in pattern.finditer(text):
            url = normalize_citation_url(self._decode_json_url(match.group(1)))
            if not url or self._is_noise_citation_url(url):
                continue
            title = ""
            title_match = re.search(
                r'"(?:title|name|docTitle|sourceTitle)"\s*:\s*"([^"\\]{2,200})"',
                text[max(0, match.start() - 300) : match.end() + 300],
            )
            if title_match:
                title = self._decode_json_url(title_match.group(1))
            self._api_citation_buffer.append({"url": url, "title": title})

    async def _install_citation_capture(self, page: Page) -> None:
        self._api_citation_buffer = []
        markers = self._citation_api_url_markers()
        if not markers:
            return

        async def _handler(response) -> None:
            try:
                if response.status != 200:
                    return
                url = response.url or ""
                if not any(marker in url for marker in markers):
                    return
                content_type = (response.headers.get("content-type") or "").lower()
                if not any(
                    token in content_type
                    for token in ("json", "text", "event-stream", "plain")
                ):
                    return
                body = await response.text()
                if not body or len(body) > 800_000:
                    return
                self._parse_api_citations(body)
            except PlaywrightError:
                return
            except Exception:  # noqa: BLE001
                return

        page.on("response", _handler)

    async def _last_message_container(self, page: Page):
        """最后一条 AI 消息的外层容器（引用多在 markdown 区块外）。"""
        answer = await self._last_answer_block(page)
        if answer is None:
            return None
        configured = self.spec.extra.get("message_container") or []
        if isinstance(configured, str):
            configured = [configured]
        xpaths = [
            "xpath=ancestor::*[@data-testid='message-block-container'][1]",
            "xpath=ancestor::*[contains(@class,'message-block-container')][1]",
            "xpath=ancestor::*[contains(@class,'assistant-message')][1]",
            "xpath=ancestor::*[contains(@class,'bot-message')][1]",
        ]
        for selector in configured:
            value = str(selector or "").strip()
            if not value:
                continue
            if value.startswith("xpath="):
                xpaths.insert(0, value)
            else:
                xpaths.insert(0, f"xpath=ancestor::{value}[1]")
        for xpath in xpaths:
            try:
                loc = answer.locator(xpath)
                if await loc.count() > 0:
                    return loc.first
            except PlaywrightError:
                continue
        return answer

    async def _extract_embedded_urls(self, root) -> list[dict[str, str]]:
        """从 data-* 及元素属性中提取外链（通义等站点引用 URL 常不在 a 标签里）。"""
        try:
            items = await root.evaluate(
                """(root) => {
                  const out = [];
                  const seen = new Set();
                  const add = (url, title) => {
                    const value = (url || '').trim();
                    if (!value.startsWith('http') || seen.has(value)) return;
                    seen.add(value);
                    out.push({
                      url: value,
                      title: (title || '').trim().slice(0, 200),
                    });
                  };
                  root.querySelectorAll('[data-url],[data-href],[data-link],[data-jump-url]').forEach((el) => {
                    const url = el.getAttribute('data-url')
                      || el.getAttribute('data-href')
                      || el.getAttribute('data-link')
                      || el.getAttribute('data-jump-url');
                    add(url, el.innerText || el.getAttribute('title') || '');
                  });
                  root.querySelectorAll('*').forEach((el) => {
                    for (const attr of el.attributes || []) {
                      const value = (attr.value || '').trim();
                      if (!value.startsWith('http') || value.length > 500) continue;
                      add(value, el.innerText || '');
                    }
                  });
                  return out;
                }"""
            )
            return items if isinstance(items, list) else []
        except PlaywrightError:
            return []

    async def _extract_http_links(self, root) -> list[dict[str, str]]:
        """从容器内抓取所有外链（选择器失效时的兜底）。"""
        try:
            items = await root.evaluate(
                """(root) => {
                  const out = [];
                  const seen = new Set();
                  root.querySelectorAll('a[href]').forEach((a) => {
                    const href = (a.getAttribute('href') || '').trim();
                    if (!href.startsWith('http')) return;
                    if (seen.has(href)) return;
                    seen.add(href);
                    const title = (a.innerText || a.getAttribute('title') || '')
                      .trim()
                      .slice(0, 200);
                    out.push({ url: href, title });
                  });
                  return out;
                }"""
            )
            return items if isinstance(items, list) else []
        except PlaywrightError:
            return []

    def _register_citation(self, citations: list[dict[str, Any]], seen: set[str], href: str, title: str) -> None:
        url = normalize_citation_url((href or "").strip())
        if not url or self._is_noise_citation_url(url) or url in seen:
            return
        seen.add(url)
        citations.append({"url": url, "title": (title or "").strip()[:200]})

    async def _collect_citation_links(self, root, seen: set[str]) -> list[dict[str, Any]]:
        citations: list[dict[str, Any]] = []
        for selector in self._citation_link_selectors():
            try:
                locator = root.locator(selector)
                count = min(await locator.count(), 50)
            except PlaywrightError:
                continue
            for i in range(count):
                try:
                    link = locator.nth(i)
                    href = (await link.get_attribute("href") or "").strip()
                    title = (await link.inner_text()).strip()[:200]
                    if not title:
                        title = (await link.get_attribute("title") or "").strip()[:200]
                    self._register_citation(citations, seen, href, title)
                except PlaywrightError:
                    continue

        for item in await self._extract_http_links(root):
            self._register_citation(
                citations,
                seen,
                str(item.get("url") or ""),
                str(item.get("title") or ""),
            )
        for item in await self._extract_embedded_urls(root):
            self._register_citation(
                citations,
                seen,
                str(item.get("url") or ""),
                str(item.get("title") or ""),
            )
        return citations

    def _is_noise_citation_url(self, url: str) -> bool:
        """过滤 AI 自身域名、CDN/埋点等非引用链接。"""
        value = normalize_citation_url((url or "").strip())
        lower = value.lower()
        if not lower.startswith("http"):
            return True
        host = (urlparse(value).hostname or "").lower()
        if not host:
            return True
        for channel_host in self._channel_hosts():
            if host == channel_host or host.endswith(f".{channel_host}"):
                return True
        ai_hosts = (
            "deepseek.com",
            "doubao.com",
            "kimi.com",
            "kimi.ai",
            "moonshot.cn",
            "yuanbao.tencent.com",
            "qianwen.com",
            "tongyi.aliyun.com",
            "aliyun.com",
            "yiyan.baidu.com",
            "chat.baidu.com",
        )
        if any(host == item or host.endswith(f".{item}") for item in ai_hosts):
            return True
        noise_hosts = (
            "w3.org",
            "wtturl.cn",
            "wtturl.com",
            "alicdn.com",
            "img.alicdn.com",
            "g.alicdn.com",
            "byteimg.com",
            "ibytedapm.com",
            "byteimg.cn",
            "zimgs.cn",
            "myquark.cn",
            "effirst.com",
            "googletagmanager.com",
            "snowflake.qq.com",
            "rumt-zh.com",
            "rdelivery.qq.com",
            "myqcloud.com",
            "hunyuan.tencent.com",
            "cdn-hybrid-prod.hunyuan.tencent.com",
        )
        if any(host == item or host.endswith(f".{item}") for item in noise_hosts):
            return True
        noise_suffixes = (".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".woff", ".woff2", ".ttf")
        if any(lower.endswith(suffix) for suffix in noise_suffixes):
            return True
        return False

    async def _click_citation_toggle(self, page: Page, locator) -> bool:
        try:
            await locator.scroll_into_view_if_needed(timeout=2000)
        except (PlaywrightError, PlaywrightTimeout):
            pass
        for action in (
            lambda: locator.click(timeout=2000),
            lambda: locator.click(force=True, timeout=2000),
            lambda: locator.evaluate("el => { el.click(); }"),
        ):
            try:
                await action()
                return True
            except (PlaywrightError, PlaywrightTimeout):
                continue
        return False

    async def _expand_citation_panel(self, page: Page) -> None:
        """部分平台引用折叠在侧栏/弹层，先尝试展开。"""
        message_root = await self._last_message_container(page)
        if message_root is not None:
            await self._expand_citation_panel_scoped(page, message_root)
        await self._expand_citation_panel_scoped(page, page)

    async def _expand_citation_panel_scoped(self, page: Page, root) -> None:
        expanded = 0
        for selector in self._citation_panel_toggles():
            try:
                locator = root.locator(selector).last
                if await locator.count() <= 0:
                    continue
                if not await locator.is_visible(timeout=800):
                    continue
                if await self._click_citation_toggle(page, locator):
                    expanded += 1
                    await page.wait_for_timeout(900)
            except (PlaywrightError, PlaywrightTimeout):
                continue
        if expanded:
            await page.wait_for_timeout(600)

    async def _extract_yuanbao_doc_titles(self, page: Page) -> list[dict[str, Any]]:
        """元宝深度思考区仅展示标题、URL 在 API 中；API 未命中时保留标题供排查。"""
        if self.channel != "yuanbao":
            return []
        try:
            titles = await page.evaluate(
                """() => Array.from(document.querySelectorAll(
                  '.hyc-component-deepsearch-cot__think__content__item__doc__title__text'
                )).map(el => (el.innerText || '').trim()).filter(Boolean)"""
            )
        except PlaywrightError:
            return []
        if not isinstance(titles, list):
            return []
        result: list[dict[str, Any]] = []
        for title in titles[:30]:
            text = str(title or "").strip()
            if text:
                result.append({"url": "", "title": text[:200]})
        return result

    async def _read_citations(self, page: Page) -> list[dict[str, Any]]:
        if not self.spec.citation_links:
            return []
        try:
            message_root = await self._last_message_container(page)
            answer_root = await self._last_answer_block(page)
            await self._expand_citation_panel(page)
            await page.wait_for_timeout(1200)

            citations: list[dict[str, Any]] = []
            seen: set[str] = set()
            scopes: list[Any] = []
            if message_root is not None:
                scopes.append(message_root)
            if answer_root is not None and answer_root != message_root:
                scopes.append(answer_root)
            scopes.append(page)
            for frame in page.frames:
                if frame != page.main_frame:
                    scopes.append(frame)

            for scope in scopes:
                found = await self._collect_citation_links(scope, seen)
                if found:
                    citations.extend(found)

            for item in self._api_citation_buffer:
                self._register_citation(
                    citations,
                    seen,
                    str(item.get("url") or ""),
                    str(item.get("title") or ""),
                )

            if not citations and self.channel == "yuanbao":
                citations.extend(await self._extract_yuanbao_doc_titles(page))

            if not citations:
                logger.debug(
                    f"[{self.channel}] 未抓到引用链接，可能未开启联网或选择器需更新"
                )
            return enrich_citations(citations)
        except PlaywrightError:
            return []

    async def _screenshot(self, page: Page, tag: str) -> str:
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        path = SCREENSHOT_DIR / f"{self.channel}_{tag}_{stamp}.png"
        try:
            await page.screenshot(path=str(path), full_page=False)
            return str(path)
        except PlaywrightError:
            return ""

    # ---------------- 对外接口 ----------------
    async def check_login(
        self, *, headless: bool = False, slow_mo_ms: int = 0
    ) -> LoginState:
        try:
            async with channel_page(
                self.profile_key, headless=headless, slow_mo_ms=slow_mo_ms
            ) as (_, page):
                await self._goto(page)
                # 无头模式下 SPA 渲染更慢，给足等待再下结论
                return await self._detect_login(
                    page, wait_ms=min(self.spec.ready_timeout_ms, 20_000)
                )
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"[{self.channel}] 登录状态检测失败: {exc}")
            return LoginState(False, f"检测失败：{exc}")

    async def open_for_login(self, *, wait_seconds: int = 300) -> LoginState:
        """有头模式打开页面，把浏览器留给用户手动扫码登录。

        登录成功（出现输入框）或超时后关闭，登录态已写入 profile 目录。
        用户登录完顺手关掉窗口是常见操作，此时不能直接判失败——登录态
        往往已经落盘，改用无头模式复核一次再定结论。
        """
        window_closed = False
        try:
            async with channel_page(self.profile_key, headless=False) as (_, page):
                await self._goto(page)
                deadline = time.monotonic() + wait_seconds
                while time.monotonic() < deadline:
                    if page.is_closed():
                        window_closed = True
                        break
                    try:
                        _ = page.url
                    except PlaywrightError:
                        window_closed = True
                        break
                    # 仅在完全偏离平台/OAuth 流程时回入口，避免打断微信扫码等登录跳转
                    if not self._should_preserve_current_page(page):
                        try:
                            await page.goto(
                                self.spec.entry_url, wait_until="domcontentloaded"
                            )
                            await page.wait_for_timeout(1500)
                        except PlaywrightError:
                            window_closed = True
                            break
                    state = await self._detect_login(page, wait_ms=1_500)
                    if state.logged_in:
                        # SPA 登录后 cookie / storage 可能稍晚写入，多等一会再关
                        await page.wait_for_timeout(3000)
                        # 再确认一次，避免弹层刚关、主界面还没出来时的误判
                        confirm = await self._detect_login(page, wait_ms=1_500)
                        if confirm.logged_in:
                            return LoginState(True, "登录成功，登录态已保存")
                    await asyncio.sleep(2)
                if not window_closed:
                    return LoginState(
                        False, "等待登录超时：页面上仍未出现输入框，请确认是否登录成功"
                    )
        except PlaywrightError as exc:
            # 典型场景：检测间隙用户恰好关掉了窗口（Target closed），转入复核
            logger.warning(f"[{self.channel}] 登录窗口异常退出，转入登录态复核: {exc}")
            window_closed = True
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"[{self.channel}] 打开登录页失败: {exc}")
            return LoginState(False, f"打开登录页失败：{exc}")

        # 窗口被手动关闭：登录态可能已保存，用无头模式确认后再写状态
        logger.info(f"[{self.channel}] 登录窗口已关闭，无头模式复核登录态")
        state = await self.check_login(headless=True)
        if state.logged_in:
            return LoginState(True, "登录成功，登录态已保存")
        return LoginState(False, f"登录窗口已关闭，但未检测到登录态：{state.message}")

    async def _ask_once(
        self,
        question: str,
        *,
        headless: bool,
        timeout_s: int,
        idle_settle_ms: int,
        enable_web_search: bool,
        screenshot_on_error: bool,
        slow_mo_ms: int,
        started: float,
    ) -> AskResult:
        async with channel_page(
            self.profile_key, headless=headless, slow_mo_ms=slow_mo_ms
        ) as (_, page):
            await self._goto(page)
            await self._raise_if_human_verification(page)

            state = await self._detect_login(page)
            if not state.logged_in:
                shot = (
                    await self._screenshot(page, "login")
                    if screenshot_on_error
                    else ""
                )
                return AskResult(
                    success=False,
                    error=f"{self.name} 未登录：{state.message}",
                    screenshot=shot,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    new_chat_ok=False,
                )

            new_chat_ok = await self._start_new_chat(page)
            if enable_web_search:
                await self._enable_web_search(page)

            await self._install_citation_capture(page)
            await self._fill_and_send(page, question)
            await self._raise_if_human_verification(page)
            answer = await self._wait_answer(
                page, timeout_s=timeout_s, idle_settle_ms=idle_settle_ms
            )

            if not answer:
                await self._raise_if_human_verification(page)
                shot = (
                    await self._screenshot(page, "empty")
                    if screenshot_on_error
                    else ""
                )
                return AskResult(
                    success=False,
                    error="未读取到回答内容，可能是选择器失效或生成超时",
                    screenshot=shot,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    new_chat_ok=new_chat_ok,
                )

            return AskResult(
                success=True,
                answer=answer,
                citations=await self._read_citations(page),
                latency_ms=int((time.perf_counter() - started) * 1000),
                new_chat_ok=new_chat_ok,
            )

    async def ask(
        self,
        question: str,
        *,
        headless: bool = True,
        timeout_s: int = 180,
        idle_settle_ms: int = 2500,
        enable_web_search: bool = True,
        screenshot_on_error: bool = True,
        slow_mo_ms: int = 0,
    ) -> AskResult:
        started = time.perf_counter()
        verified_once = False
        while True:
            try:
                return await self._ask_once(
                    question,
                    headless=headless,
                    timeout_s=timeout_s,
                    idle_settle_ms=idle_settle_ms,
                    enable_web_search=enable_web_search,
                    screenshot_on_error=screenshot_on_error,
                    slow_mo_ms=slow_mo_ms,
                    started=started,
                )
            except HumanVerificationRequired as exc:
                if not self._human_verify_enabled() or not headless or verified_once:
                    return AskResult(
                        success=False,
                        error=f"{self.name} 出现人机验证，请稍后重试或在有头模式下完成验证",
                        latency_ms=int((time.perf_counter() - started) * 1000),
                    )
                if await self._assist_human_verification(exc.url):
                    verified_once = True
                    continue
                return AskResult(
                    success=False,
                    error=f"{self.name} 人机验证超时，请在弹出的浏览器中完成验证后重试",
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception(f"[{self.channel}] 提问失败: {exc}")
                return AskResult(
                    success=False,
                    error=str(exc),
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
