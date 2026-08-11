"""自媒体后台 DOM 投递公共工具。"""

from __future__ import annotations

from playwright.async_api import Page


async def fill_first_visible(page: Page, selectors: tuple[str, ...], value: str) -> bool:
    for selector in selectors:
        try:
            loc = page.locator(selector).first
            if await loc.is_visible(timeout=2_000):
                await loc.click(timeout=5_000)
                await loc.fill(value, timeout=10_000)
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


async def click_first_visible(page: Page, selectors: tuple[str, ...]) -> bool:
    for selector in selectors:
        try:
            loc = page.locator(selector).first
            if await loc.is_visible(timeout=2_000):
                await loc.click(timeout=8_000)
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


async def paste_html(page: Page, selectors: tuple[str, ...], html: str) -> bool:
    """把 HTML 写入 contenteditable / 编辑器。"""
    for selector in selectors:
        try:
            loc = page.locator(selector).first
            if not await loc.count():
                continue
            await loc.click(timeout=8_000)
            await page.wait_for_timeout(300)
            ok = await page.evaluate(
                """([sel, html]) => {
                  const el = document.querySelector(sel);
                  if (!el) return false;
                  el.focus();
                  try {
                    document.execCommand('selectAll', false);
                    document.execCommand('insertHTML', false, html);
                    return true;
                  } catch (e) {
                    el.innerHTML = html;
                    return true;
                  }
                }""",
                [selector, html],
            )
            if ok:
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


async def url_looks_logged_in(page: Page, *, deny_keywords: tuple[str, ...] = ()) -> bool:
    url = (page.url or "").lower()
    denies = deny_keywords or (
        "login",
        "signin",
        "signup",
        "register",
        "passport",
        "auth/page",
        "/login.",
    )
    return bool(url) and not any(k in url for k in denies)
