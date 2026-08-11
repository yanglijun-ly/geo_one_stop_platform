"""End-to-end: upload local image + paste + publish (draft=False)."""
from __future__ import annotations

import asyncio
from pathlib import Path

from playwright.async_api import async_playwright

from app.services.browser import restore_context_state
from app.services.publish.base import PublishContext, PublishResult
from app.services.publish.netease import NeteasePublisher

PROFILE = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\browser_profiles\publish_netease_41"
IMG = Path(r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\uploads\0a1df6015dd045f4b4cd64c6c8fd5995.png")


async def main() -> None:
    pub = NeteasePublisher()
    html = (
        "<p>螃蟹账号图文联调正文，需要足够字数以便网易号顺利发布。" * 8
        + f'</p><p><img src="/uploads/{IMG.name}"/></p>'
        + "<p>第二段补充说明，验证本地图片已上传到网易图床后可正常展示。</p>"
    )
    ctx = PublishContext(
        article_id=5,
        title="图文联调标题足够长一二",
        content=html,
        cover_url=f"/uploads/{IMG.name}",
        credentials={"wemedia_id": "W7690663108383322522"},
        options={
            "cover_layout": "auto",
            "content_declaration": "none",
            "publish_mode": "publish",
        },
        payload={
            "title": "图文联调标题足够长一二",
            "content": html,
            "publish_mode": "publish",
            "cover_layout": "auto",
            "content_declaration": "none",
        },
    )

    async with async_playwright() as p:
        browser_ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        await restore_context_state(browser_ctx, "publish_netease_41")
        page = browser_ctx.pages[0] if browser_ctx.pages else await browser_ctx.new_page()
        try:
            result = await pub.publish_via_dom(ctx, browser_ctx, page)
            print("SUCCESS", result.success, result.url, result.message)
            for line in (result.logs or [])[-20:]:
                print("LOG", line)
        except Exception as e:
            print("FAIL", type(e).__name__, e)
            try:
                await page.screenshot(
                    path=r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\netease_e2e_fail.png",
                    full_page=True,
                )
            except Exception:
                pass
        await browser_ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
