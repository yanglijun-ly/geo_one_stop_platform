"""Probe TapTap autosave + publish confirm (含弹窗/直接发布)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

from app.services.browser import restore_context_state
from app.services.publish.dom_utils import fill_first_visible, paste_html
from app.services.publish.taptap import TapTapPublisher

PROFILE = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\browser_profiles\publish_taptap_37"
OUT = Path(
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\taptap_submit_fix.json"
)
SHOT = Path(
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\taptap_submit_fix.png"
)


async def main() -> None:
    pub = TapTapPublisher()
    posts: list[dict] = []
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1400, "height": 900}
        )
        await restore_context_state(ctx, "publish_taptap_37")
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        async def on_resp(resp):
            if resp.request.method not in {"POST", "PUT", "PATCH"}:
                return
            u = resp.url
            if "google-analytics" in u or "hm.baidu" in u:
                return
            if "webapiv2" not in u and "qiniup" not in u and "moment" not in u:
                return
            try:
                text = await resp.text()
            except Exception as e:
                text = f"<err {e}>"
            posts.append(
                {
                    "status": resp.status,
                    "method": resp.request.method,
                    "url": u[:320],
                    "body": (text or "")[:500],
                }
            )

        page.on("response", on_resp)
        await page.goto(
            "https://www.taptap.cn/creator/edit?type=topic",
            wait_until="domcontentloaded",
            timeout=60_000,
        )
        await page.wait_for_timeout(2500)
        await pub._dismiss_editor_dialogs(page, prefer_fresh=True)

        await fill_first_visible(
            page, pub.title_selectors, "正式发布探测标题一二三四"
        )
        await paste_html(
            page,
            pub.body_selectors,
            "<p>" + ("正文正式发布探测。" * 30) + "</p>",
        )
        await page.wait_for_timeout(1500)
        await pub._dismiss_editor_dialogs(page, prefer_fresh=False)

        footer1 = await page.evaluate(
            """() => (document.querySelector('.config-bottom')||{}).innerText||''"""
        )
        save_html = await page.evaluate(
            """() => {
              const el = document.querySelector('.config-bottom__fixed-info-save');
              return el ? {text: el.innerText, html: el.outerHTML.slice(0,400)} : null;
            }"""
        )

        # 等自动保存
        idle = await pub._wait_autosave_idle(page, timeout_s=40)
        footer2 = await page.evaluate(
            """() => (document.querySelector('.config-bottom')||{}).innerText||''"""
        )
        autosave_posts = [x for x in posts if "qiniup" not in x["url"]]

        # 正式发布路径
        clicked = await pub._click_editor_publish(page)
        await page.wait_for_timeout(1500)
        await pub._dismiss_editor_dialogs(page, prefer_fresh=False)
        try:
            direct = page.get_by_text("直接发布", exact=True).first
            if await direct.is_visible(timeout=2000):
                await direct.click(timeout=3000)
        except Exception:
            pass
        await page.wait_for_timeout(8000)

        footer3 = await page.evaluate(
            """() => (document.querySelector('.config-bottom')||{}).innerText||''"""
        )
        dialogs = await page.evaluate(
            """() => {
              const texts=[];
              for (const el of document.querySelectorAll('.tap-dialog,.tap-modal,[role=dialog],.van-dialog')) {
                const t=(el.innerText||'').trim();
                if (t) texts.push(t.slice(0,200));
              }
              return texts;
            }"""
        )
        await page.screenshot(path=str(SHOT), full_page=False)
        OUT.write_text(
            json.dumps(
                {
                    "idle": idle,
                    "footer_after_fill": footer1,
                    "footer_after_idle": footer2,
                    "footer_after_pub": footer3,
                    "save_html": save_html,
                    "clicked_publish": clicked,
                    "url": page.url,
                    "dialogs": dialogs,
                    "autosave_related": autosave_posts[-20:],
                    "all_posts": posts[-30:],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print("wrote", OUT, "idle", idle, "url", page.url, "posts", len(posts))
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
