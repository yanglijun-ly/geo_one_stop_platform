"""Probe TapTap save-draft / publish API responses."""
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
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\taptap_draft_api.json"
)
IMG = Path(
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\uploads\d40b1866c79047949bcc5590770c346b.png"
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
            if any(
                k in u
                for k in (
                    "moment",
                    "draft",
                    "topic",
                    "publish",
                    "upload",
                    "qiniu",
                    "webapiv2",
                )
            ):
                try:
                    text = await resp.text()
                except Exception as e:
                    text = f"<err {e}>"
                posts.append(
                    {
                        "status": resp.status,
                        "method": resp.request.method,
                        "url": u[:280],
                        "body": (text or "")[:600],
                    }
                )

        page.on("response", on_resp)
        await page.goto(
            "https://www.taptap.cn/creator/edit?type=topic",
            wait_until="domcontentloaded",
            timeout=60_000,
        )
        await page.wait_for_timeout(3000)
        await fill_first_visible(
            page, pub.title_selectors, "草稿接口探测标题足够长一二"
        )
        await paste_html(
            page,
            pub.body_selectors,
            "<p>" + ("正文探测内容。" * 40) + "</p>",
        )
        await page.wait_for_timeout(1000)

        # cover
        try:
            await page.locator(".editor-post-setting-cover-upload").get_by_text(
                "添加封面"
            ).first.click(timeout=3000)
            await page.wait_for_timeout(500)
            fi = page.locator(
                "input.editor-post-setting-cover-upload__option-upload-button"
            ).first
            if await fi.count():
                await fi.set_input_files(str(IMG))
                await page.wait_for_timeout(4000)
        except Exception as e:
            posts.append({"cover_err": str(e)})

        before = len(posts)
        await pub._click_save_draft(page)
        await page.wait_for_timeout(5000)
        after_draft = posts[before:]

        before2 = len(posts)
        await pub._click_editor_publish(page)
        await page.wait_for_timeout(2000)
        for sel in (
            "button:has-text('确定发布')",
            "button:has-text('确认发布')",
            ".tap-dialog button.tap-button--primary",
            "button:has-text('确定')",
        ):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=800):
                    await loc.click()
                    break
            except Exception:
                pass
        await page.wait_for_timeout(5000)
        after_pub = posts[before2:]

        hints = await page.evaluate(
            """() => {
              const texts=[];
              for (const el of document.querySelectorAll('body *')) {
                const t=(el.innerText||'').trim();
                if (!t || t.length>80) continue;
                if (/成功|失败|草稿|发布|保存|请/.test(t)) texts.push(t);
              }
              return [...new Set(texts)].slice(0,40);
            }"""
        )
        footer = await page.evaluate(
            """() => (document.querySelector('.config-bottom')||{}).innerText||''"""
        )
        OUT.write_text(
            json.dumps(
                {
                    "after_draft": after_draft,
                    "after_pub": after_pub,
                    "all_posts": posts[-40:],
                    "hints": hints,
                    "footer": footer,
                    "url": page.url,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print("wrote", OUT, "draft_apis", len(after_draft), "pub_apis", len(after_pub))
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
