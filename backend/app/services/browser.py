"""Playwright 持久化浏览器上下文。

GEO 观测和自动发文都要"登录一次、之后反复复用"，做法是每个身份一个独立的
persistent context 目录，登录态（Cookie、localStorage、IndexedDB）全落在里面。
用户有头模式登录一次，之后无头模式也能继续用，直到平台主动踢下线。

同一个 profile 目录不能被两个 context 同时打开，所以按 key 加锁串行使用；
不同 key 之间可以并行。

注意：许多平台（含网易）下发的是「会话 Cookie」（无 Expires）。Chromium 在
context.close() 时会清掉它们，导致下次打开 profile 又回到登录页。因此这里在
关闭前把 Cookie 硬化并额外写入 storage_state.json，下次启动再灌回去。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, Page, async_playwright

from app.core.config import BACKEND_DIR, settings
from app.core.logging import logger

# 默认注入一个常见的桌面 UA，降低被识别为自动化的概率
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 抹掉 navigator.webdriver 等最明显的自动化特征
STEALTH_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN', 'zh'] });
Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
window.chrome = window.chrome || { runtime: {} };
"""

SCREENSHOT_DIR = BACKEND_DIR / "data" / "screenshots"
STORAGE_STATE_NAME = "storage_state.json"
# 会话 Cookie 硬化后的默认有效期（秒）
SESSION_COOKIE_TTL_S = 10 * 24 * 3600

_locks: dict[str, asyncio.Lock] = {}


def safe_key(*parts: object) -> str:
    """把任意标识拼成能当目录名用的 key。"""
    raw = "_".join(str(p) for p in parts if p not in (None, ""))
    return re.sub(r"[^A-Za-z0-9_.-]", "_", raw) or "default"


def profile_dir(key: str) -> Path:
    path = settings.resolved_browser_profile_dir / key
    path.mkdir(parents=True, exist_ok=True)
    return path


def storage_state_path(key: str) -> Path:
    return profile_dir(key) / STORAGE_STATE_NAME


def _lock(key: str) -> asyncio.Lock:
    if key not in _locks:
        _locks[key] = asyncio.Lock()
    return _locks[key]


def _normalize_cookie(raw: dict[str, Any], *, default_expires: float) -> dict[str, Any] | None:
    name = raw.get("name")
    value = raw.get("value")
    if not name or value is None:
        return None
    item: dict[str, Any] = {
        "name": name,
        "value": value,
        "domain": raw.get("domain") or "",
        "path": raw.get("path") or "/",
    }
    if not item["domain"]:
        url = str(raw.get("url") or "")
        if url.startswith("http"):
            item["url"] = url
            item.pop("domain", None)
        else:
            return None
    expires = raw.get("expires")
    if expires is None or float(expires) <= 0:
        item["expires"] = default_expires
    else:
        item["expires"] = float(expires)
    if "httpOnly" in raw:
        item["httpOnly"] = bool(raw["httpOnly"])
    if "secure" in raw:
        item["secure"] = bool(raw["secure"])
    same_site = raw.get("sameSite")
    if same_site in ("Strict", "Lax", "None"):
        item["sameSite"] = same_site
    return item


async def harden_session_cookies(
    context: BrowserContext, *, ttl_s: int = SESSION_COOKIE_TTL_S
) -> int:
    """把无 Expires 的会话 Cookie 写成带过期时间，便于写入磁盘/storage_state。"""
    try:
        cookies = await context.cookies()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"读取 Cookie 失败，无法硬化: {exc}")
        return 0
    if not cookies:
        return 0
    expires = time.time() + ttl_s
    hardened: list[dict[str, Any]] = []
    changed = 0
    for c in cookies:
        item = _normalize_cookie(c, default_expires=expires)
        if not item:
            continue
        if c.get("expires") is None or float(c.get("expires") or -1) <= 0:
            changed += 1
        hardened.append(item)
    if not hardened:
        return 0
    try:
        await context.add_cookies(hardened)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"回写硬化 Cookie 失败: {exc}")
        return 0
    return changed


async def persist_context_state(context: BrowserContext, key: str) -> None:
    """关闭浏览器前落盘：硬化会话 Cookie + 写 storage_state.json。"""
    path = storage_state_path(key)
    changed = await harden_session_cookies(context)
    try:
        await context.storage_state(path=str(path))
        logger.info(
            f"[{key}] 登录态已额外落盘 storage_state "
            f"(hardened_session_cookies={changed}) -> {path.name}"
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[{key}] 写入 storage_state 失败: {exc}")


async def restore_context_state(context: BrowserContext, key: str) -> None:
    """启动时若 Chromium 会话 Cookie 已丢，从 storage_state.json 灌回。"""
    path = storage_state_path(key)
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[{key}] 读取 storage_state 失败: {exc}")
        return
    raw_cookies = data.get("cookies") or []
    if not raw_cookies:
        return
    expires = time.time() + SESSION_COOKIE_TTL_S
    cookies: list[dict[str, Any]] = []
    for c in raw_cookies:
        item = _normalize_cookie(c, default_expires=expires)
        if item:
            cookies.append(item)
    if not cookies:
        return
    try:
        await context.add_cookies(cookies)
        logger.info(f"[{key}] 已从 storage_state 恢复 {len(cookies)} 条 Cookie")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[{key}] 恢复 storage_state Cookie 失败: {exc}")


@asynccontextmanager
async def persistent_page(
    key: str,
    *,
    headless: bool = True,
    slow_mo_ms: int = 0,
    user_agent: str | None = None,
) -> AsyncIterator[tuple[BrowserContext, Page]]:
    """打开某个身份的浏览器页面，退出时自动关闭。"""
    async with _lock(key):
        directory = profile_dir(key)
        logger.info(f"[{key}] 启动浏览器 headless={headless} profile={directory}")
        async with async_playwright() as pw:
            # 无头：固定视口保证自动化稳定。
            # 有头登录：禁用固定视口并最大化窗口——公司机常见 125%/150% DPI，
            # 固定 1440x900 时窗口会被裁切，表现为「只露出半页、点不到登录」。
            chrome_args = [
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ]
            launch_kwargs: dict[str, Any] = {
                "user_data_dir": str(directory),
                "headless": headless,
                "slow_mo": slow_mo_ms or 0,
                "user_agent": user_agent or DEFAULT_UA,
                "locale": "zh-CN",
                "timezone_id": "Asia/Shanghai",
            }
            if headless:
                launch_kwargs["viewport"] = {"width": 1440, "height": 900}
                launch_kwargs["args"] = chrome_args
            else:
                launch_kwargs["no_viewport"] = True
                launch_kwargs["args"] = [
                    *chrome_args,
                    "--start-maximized",
                    "--force-device-scale-factor=1",
                ]
            context = await pw.chromium.launch_persistent_context(**launch_kwargs)
            await context.add_init_script(STEALTH_SCRIPT)
            await restore_context_state(context, key)
            page = context.pages[0] if context.pages else await context.new_page()
            if not headless:
                try:
                    # 再兜一层：部分 Windows 下 --start-maximized 不生效
                    cdp = await context.new_cdp_session(page)
                    win = await cdp.send("Browser.getWindowForTarget")
                    await cdp.send(
                        "Browser.setWindowBounds",
                        {
                            "windowId": win["windowId"],
                            "bounds": {"windowState": "maximized"},
                        },
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"[{key}] 最大化窗口失败（可忽略）: {exc}")
            try:
                yield context, page
            finally:
                try:
                    await persist_context_state(context, key)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"[{key}] 落盘登录态异常: {exc}")
                try:
                    await context.close()
                except Exception as exc:  # noqa: BLE001 关闭失败不该影响主流程
                    logger.warning(f"[{key}] 关闭浏览器异常: {exc}")


async def clear_profile(key: str) -> None:
    """清空登录态，用于「退出登录 / 重新登录」。"""
    import shutil

    directory = settings.resolved_browser_profile_dir / key
    if directory.exists():
        await asyncio.to_thread(shutil.rmtree, directory, True)
    logger.info(f"[{key}] 已清除浏览器登录态")


def has_profile(key: str) -> bool:
    """profile 目录里有内容才说明登录过，光有空目录不算。"""
    directory = settings.resolved_browser_profile_dir / key
    if storage_state_path(key).exists():
        return True
    return directory.exists() and any(directory.iterdir())


async def take_screenshot(page: Page, key: str, tag: str) -> str:
    """出错时留一张现场图，方便定位是风控、验证码还是选择器失效。"""
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = SCREENSHOT_DIR / f"{key}_{tag}_{stamp}.png"
    try:
        await page.screenshot(path=str(path), full_page=True)
        return str(path)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[{key}] 截图失败: {exc}")
        return ""
