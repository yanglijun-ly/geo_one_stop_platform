"""Probe cover-picture modal for local upload."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from playwright.async_api import async_playwright

from app.services.browser import restore_context_state

PROFILE = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\browser_profiles\publish_netease_41"
EDITOR = "https://mp.163.com/subscribe_v4/index.html#/article-publish?wemediaId=W7690663108383322522"
IMG = str(
    Path(
        r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\uploads\0a1df6015dd045f4b4cd64c6c8fd5995.png"
    )
)
OUT = Path(
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\netease_cover_modal.json"
)


async def main() -> None:
    posts: list[dict] = []
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        await restore_context_state(ctx, "publish_netease_41")
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        async def on_response(resp):
            if resp.request.method in {"POST", "PUT"} and any(
                k in resp.url
                for k in ("upload", "pic", "cover", "material", "addPic")
            ):
                try:
                    t = await resp.text()
                except Exception as e:
                    t = str(e)
                posts.append(
                    {"status": resp.status, "url": resp.url[:260], "body": t[:800]}
                )

        page.on("response", on_response)
        await page.goto(EDITOR, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3500)
        try:
            await page.locator(".ne-modal button:has-text('确认')").first.click(
                timeout=1000
            )
        except Exception:
            pass
        await page.locator("label.cover-pic__radio").filter(
            has_text=re.compile(r"^单图$")
        ).first.click(timeout=3000)
        await page.wait_for_timeout(500)
        await page.locator(".cover-pic__single__content-btn").first.click(timeout=5000)
        await page.wait_for_timeout(2000)

        modal = await page.evaluate(
            """() => {
              const m = document.querySelector('.ne-modal.cover-picture')
                || document.querySelector('.cover-picture')
                || document.querySelector('.ne-modal');
              if (!m) return null;
              const inputs = [...m.querySelectorAll('input')].map(el => ({
                type: el.type, accept: el.accept || '', cls: el.className, id: el.id || ''
              }));
              const texts = [];
              for (const el of m.querySelectorAll('button, [role=button], .ne-button, div, span, a, label')) {
                const t = (el.innerText || '').trim();
                if (!t || t.length > 24) continue;
                if (/上传|本地|确定|确认|使用|素材|图片|相册|电脑/.test(t)) {
                  texts.push({ tag: el.tagName, cls: el.className, text: t });
                }
              }
              // unique by text+cls
              const seen = new Set();
              const buttons = [];
              for (const item of texts) {
                const k = item.text + '|' + item.cls;
                if (seen.has(k)) continue;
                seen.add(k);
                buttons.push(item);
                if (buttons.length >= 40) break;
              }
              return {
                text: (m.innerText || '').slice(0, 1000),
                inputs,
                buttons,
                classes: m.className,
              };
            }"""
        )

        upload_result: dict = {}
        fi = page.locator(
            ".ne-modal.cover-picture input[type=file], .cover-picture input[type=file], .ne-modal input[type=file]"
        )
        cnt = await fi.count()
        if cnt:
            await fi.first.set_input_files(IMG)
            await page.wait_for_timeout(4000)
            upload_result = {"via": "input", "count": cnt}
        else:
            for text in ("本地上传", "上传图片", "上传", "添加图片", "电脑上传"):
                loc = page.locator(".ne-modal").get_by_text(text, exact=False).first
                try:
                    if not await loc.is_visible(timeout=800):
                        continue
                    async with page.expect_file_chooser(timeout=5_000) as fc:
                        await loc.click()
                    chooser = await fc.value
                    await chooser.set_files(IMG)
                    await page.wait_for_timeout(4000)
                    upload_result = {"via": text}
                    break
                except Exception as e:
                    upload_result = {"err": str(e)[:250], "text": text}

        for lab in ("确定", "确认", "使用", "完成"):
            try:
                b = page.locator(".ne-modal button").filter(
                    has_text=re.compile(rf"^{lab}$")
                ).first
                if await b.is_visible(timeout=600):
                    await b.click()
                    await page.wait_for_timeout(1500)
            except Exception:
                pass

        after = await page.evaluate(
            """() => {
              const body = document.querySelector('.cover-pic__body');
              return {
                modalStill: !!document.querySelector('.ne-modal.cover-picture'),
                coverImgs: body
                  ? [...body.querySelectorAll('img')].map(i => i.src).slice(0, 3)
                  : [],
                coverText: body ? (body.innerText || '').slice(0, 200) : '',
              };
            }"""
        )
        await page.screenshot(path=str(OUT.with_suffix(".png")), full_page=True)
        OUT.write_text(
            json.dumps(
                {
                    "modal": modal,
                    "upload_result": upload_result,
                    "after": after,
                    "posts": posts,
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
