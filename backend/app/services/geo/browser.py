"""GEO 通道的浏览器上下文。

通用的 persistent context 逻辑已提到 app.services.browser（发文模块也要用），
这里只保留 GEO 侧的命名习惯：一个 channel 一个 profile 目录。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from playwright.async_api import BrowserContext, Page

from app.services.browser import DEFAULT_UA, STEALTH_SCRIPT
from app.services.browser import clear_profile as _clear_profile
from app.services.browser import persistent_page, profile_dir as _profile_dir

__all__ = [
    "DEFAULT_UA",
    "STEALTH_SCRIPT",
    "channel_page",
    "clear_profile",
    "profile_dir",
]


def profile_dir(channel: str) -> Path:
    return _profile_dir(channel)


async def clear_profile(channel: str) -> None:
    await _clear_profile(channel)


@asynccontextmanager
async def channel_page(
    channel: str,
    *,
    headless: bool = True,
    slow_mo_ms: int = 0,
    user_agent: str | None = None,
) -> AsyncIterator[tuple[BrowserContext, Page]]:
    async with persistent_page(
        channel,
        headless=headless,
        slow_mo_ms=slow_mo_ms,
        user_agent=user_agent,
    ) as pair:
        yield pair
