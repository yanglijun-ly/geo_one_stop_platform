"""Probe NetEase image upload API and publish blockers."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from playwright.async_api import async_playwright

from app.services.browser import restore_context_state
from app.services.publish.dom_utils import fill_first_visible
from app.services.publish.netease import NeteasePublisher

PROFILE = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\browser_profiles\publish_netease_41"
EDITOR = "https://mp.163.com/subscribe_v4/index.html#/article-publish?wemediaId=W7690663108383322522"
OUT = Path(r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\netease_upload_probe.json")


async def main() -> None:
    pub = NeteasePublisher()
    hits: set[str] = set()
    posts: list[dict] = []

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        await restore_context_state(ctx, "publish_netease_41")
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        def on_request(req):
            u = req.url
            if any(
                k in u.lower()
                for k in ("upload", "image", "img", "file", "nos", "pic")
            ):
                hits.add(f"{req.method} {u[:200]}")

        async def on_response(resp):
            u = resp.url
            if any(
                k in u.lower()
                for k in ("upload", "image", "img", "publish", "article")
            ):
                try:
                    if resp.request.method in {"POST", "PUT"}:
                        posts.append(
                            {
                                "status": resp.status,
                                "url": u[:220],
                                "method": resp.request.method,
                            }
                        )
                except Exception:
                    pass

        page.on("request", on_request)
        page.on("response", on_response)

        await page.goto(EDITOR, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(4000)
        await fill_first_visible(page, pub.title_selectors, "图文上传探测标题足够长一二")
        await pub._paste_netease_html(
            page, "<p>正文探测，用于观察封面与发布校验提示。</p>" * 8
        )
        await page.wait_for_timeout(1000)

        # select 单图 and try upload a local file if exists
        try:
            await page.locator("label.cover-pic__radio").filter(
                has_text=re.compile(r"^单图$")
            ).first.click(timeout=3000)
        except Exception as e:
            print("cover click", e)

        uploads = list(
            Path(
                r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\uploads"
            ).glob("*.png")
        )[:1]
        if uploads:
            local = uploads[0]
            print("upload file", local)
            try:
                inputs = page.locator("input[type=file]")
                print("file inputs", await inputs.count())
                if await inputs.count():
                    await inputs.first.set_input_files(str(local))
                    await page.wait_for_timeout(4000)
                else:
                    btn = page.locator("text=上传图片").first
                    async with page.expect_file_chooser(timeout=8000) as fc:
                        await btn.click()
                    chooser = await fc.value
                    await chooser.set_files(str(local))
                    await page.wait_for_timeout(4000)
            except Exception as e:
                print("cover upload err", e)

        # try editor image button
        for sel in (
            "button[title*='图片']",
            "button[aria-label*='图片']",
            "[class*=toolbar] [class*=image]",
            "text=图片",
        ):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=600):
                    print("toolbar", sel)
                    await loc.click(timeout=2000)
                    await page.wait_for_timeout(1000)
                    break
            except Exception:
                continue

        # click publish and capture toast/modal
        await pub._click_exact_footer_button(page, prefer_draft=False)
        await page.wait_for_timeout(3000)
        hint = await page.evaluate(
            """() => {
              const texts = [];
              for (const el of document.querySelectorAll('body *')) {
                const t = (el.innerText || '').trim();
                if (!t || t.length > 60) continue;
                if (/封面|声明|上传|失败|成功|请|校验|必填|图片/.test(t)) texts.push(t);
              }
              return [...new Set(texts)].slice(0, 40);
            }"""
        )
        await page.screenshot(
            path=r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\netease_publish_block.png",
            full_page=True,
        )

        # scrape JS for upload endpoints
        scripts = await page.evaluate(
            """() => [...document.querySelectorAll('script[src]')].map(s => s.src)"""
        )
        api_hits: set[str] = set()
        for src in scripts:
            try:
                body = await (await page.request.get(src)).text()
            except Exception:
                continue
            for m in re.findall(
                r"[\"'](/[^\"']*(?:upload|image|img|nos|pic)[^\"']*)[\"']",
                body,
                flags=re.I,
            ):
                if len(m) < 120:
                    api_hits.add(m)
            for m in re.findall(
                r"https?://[^\"'\\s]{0,100}(?:upload|nos|img|image)[^\"'\\s]{0,80}",
                body,
                flags=re.I,
            ):
                api_hits.add(m[:180])

        data = {
            "hints": hint,
            "req_hits": sorted(hits)[:80],
            "posts": posts[:40],
            "api_hits": sorted(api_hits)[:120],
            "url": page.url,
        }
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print("wrote", OUT)
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
