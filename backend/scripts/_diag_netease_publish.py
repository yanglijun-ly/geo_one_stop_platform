"""Diagnose why publish stays on editor after click."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from playwright.async_api import async_playwright

from app.services.browser import restore_context_state
from app.services.publish.base import PublishContext, PublishResult
from app.services.publish.dom_utils import fill_first_visible
from app.services.publish.netease import NeteasePublisher

PROFILE = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\browser_profiles\publish_netease_41"
EDITOR = "https://mp.163.com/subscribe_v4/index.html#/article-publish?wemediaId=W7690663108383322522"
IMG = Path(r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\uploads\0a1df6015dd045f4b4cd64c6c8fd5995.png")
OUT = Path(r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\netease_publish_diag.json")


async def main() -> None:
    pub = NeteasePublisher()
    posts: list[dict] = []
    html = (
        "<p>诊断发布失败原因的正文，凑够字数。" * 12
        + f'</p><p><img src="/uploads/{IMG.name}"/></p>'
    )

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        await restore_context_state(ctx, "publish_netease_41")
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        async def on_response(resp):
            if resp.request.method not in {"POST", "PUT"}:
                return
            u = resp.url
            if any(
                k in u
                for k in ("publish", "article", "draft", "save", "cover", "check")
            ):
                try:
                    text = await resp.text()
                except Exception as e:
                    text = f"<err {e}>"
                posts.append(
                    {
                        "status": resp.status,
                        "url": u[:300],
                        "body": text[:2000],
                    }
                )

        page.on("response", on_response)
        await page.goto(EDITOR, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3500)
        await pub._dismiss_blocking_modals(page)

        result = PublishResult(success=False)
        pctx = PublishContext(
            article_id=5,
            title="诊断发布标题足够长",
            content=html,
            cover_url=f"/uploads/{IMG.name}",
            credentials={"wemedia_id": "W7690663108383322522"},
            options={"cover_layout": "single", "content_declaration": "none", "publish_mode": "publish"},
            payload={
                "title": "诊断发布标题足够长",
                "content": html,
                "cover_layout": "single",
                "cover_image": f"/uploads/{IMG.name}",
                "content_declaration": "none",
                "publish_mode": "publish",
            },
        )
        content = await pub._rewrite_content_images(
            ctx, html, result, wemedia_id="W7690663108383322522", page=page
        )
        await fill_first_visible(page, pub.title_selectors, "诊断发布标题足够长")
        body = pub._prepare_body_html(content, title="诊断发布标题足够长")
        await pub._paste_netease_html(page, body)
        await page.wait_for_timeout(1000)
        await pub._apply_publish_options(pctx, ctx, page, result)
        await pub._dismiss_blocking_modals(page)

        # dump form state
        form_state = await page.evaluate(
            """() => {
              const text = (sel) => {
                const el = document.querySelector(sel);
                return el ? (el.innerText||'').slice(0,200) : '';
              };
              const cover = document.querySelector('.cover-pic, [class*=cover-pic]');
              const decl = [...document.querySelectorAll('.ne-easy-form-field')]
                .find(el => (el.innerText||'').includes('声明'));
              return {
                coverText: cover ? cover.innerText.slice(0,300) : '',
                coverHtmlHasImg: !!(cover && cover.querySelector('img')),
                declText: decl ? decl.innerText.slice(0,200) : '',
                footer: text('.post-footer'),
                title: (document.querySelector('textarea')||{}).value || '',
                bodyLen: (document.querySelector('.public-DraftEditor-content')||{}).innerText?.length || 0,
              };
            }"""
        )

        await pub._click_exact_footer_button(page, prefer_draft=False)
        await page.wait_for_timeout(2000)
        # confirm dialogs
        for sel in (
            "button:has-text('确定')",
            "button:has-text('确认')",
            "button:has-text('确认发布')",
            ".ne-modal button.ne-button-color-primary",
        ):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=800):
                    await loc.click(timeout=2000)
                    await page.wait_for_timeout(1000)
            except Exception:
                pass
        await page.wait_for_timeout(5000)

        hints = await page.evaluate(
            """() => {
              const texts = [];
              for (const el of document.querySelectorAll('body *')) {
                const t = (el.innerText || '').trim();
                if (!t || t.length > 100) continue;
                if (/封面|声明|失败|成功|请|校验|必填|错误|不能|拦截|字数/.test(t)) texts.push(t);
              }
              return [...new Set(texts)].slice(0, 60);
            }"""
        )
        await page.screenshot(
            path=str(OUT.with_suffix(".png")),
            full_page=True,
        )
        OUT.write_text(
            json.dumps(
                {
                    "form_state": form_state,
                    "result_logs": result.logs,
                    "hints": hints,
                    "posts": posts[-30:],
                    "url": page.url,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print("wrote", OUT)
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
