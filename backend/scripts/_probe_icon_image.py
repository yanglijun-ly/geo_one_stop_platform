"""Click toolbar icon_image, upload local file, publish."""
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
IMG = str(
    Path(
        r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\uploads\0a1df6015dd045f4b4cd64c6c8fd5995.png"
    )
)
OUT = Path(
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\netease_icon_image.json"
)


async def main() -> None:
    pub = NeteasePublisher()
    posts: list[dict] = []
    log: list[str] = []
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        await restore_context_state(ctx, "publish_netease_41")
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        async def on_response(resp):
            if resp.request.method in {"POST", "PUT"} and any(
                k in resp.url for k in ("upload", "pic", "publish", "article", "cover")
            ):
                try:
                    t = await resp.text()
                except Exception as e:
                    t = str(e)
                posts.append(
                    {"status": resp.status, "url": resp.url[:260], "body": t[:1200]}
                )

        page.on("response", on_response)
        await page.goto(EDITOR, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3500)
        await pub._dismiss_blocking_modals(page)

        await fill_first_visible(page, pub.title_selectors, "工具栏图标插图标题足够长")
        await pub._paste_netease_html(
            page, "<p>" + ("网易图文工具栏插图正文内容。" * 18) + "</p>"
        )
        await page.locator(".public-DraftEditor-content").click()
        await page.wait_for_timeout(400)

        icon = page.locator('img.twoStatusIcon[src*="icon_image"]').first
        # may open filechooser or modal
        try:
            async with page.expect_file_chooser(timeout=4_000) as fc:
                await icon.click(timeout=5_000)
            chooser = await fc.value
            await chooser.set_files(IMG)
            log.append("direct filechooser")
        except Exception as e:
            log.append(f"no direct chooser: {e}")
            await icon.click(timeout=5_000)
            await page.wait_for_timeout(1500)
            modal = await page.evaluate(
                """() => {
                  const m = document.querySelector('.ne-modal');
                  if (!m) return null;
                  return {
                    cls: m.className,
                    text: (m.innerText||'').slice(0,600),
                    inputs: [...m.querySelectorAll('input')].map(i => ({
                      type:i.type, accept:i.accept||'', cls:i.className
                    })),
                  };
                }"""
            )
            log.append(f"modal={json.dumps(modal, ensure_ascii=False)[:300]}")
            fi = page.locator(".ne-modal input[type=file], input[type=file]")
            # prefer image accept
            count = await fi.count()
            uploaded = False
            for i in range(count):
                accept = (await fi.nth(i).get_attribute("accept")) or ""
                if accept and "image" not in accept and "png" not in accept and "*" not in accept:
                    if ".doc" in accept:
                        continue
                try:
                    await fi.nth(i).set_input_files(IMG)
                    log.append(f"set input {i} accept={accept}")
                    uploaded = True
                    break
                except Exception as err:
                    log.append(f"input {i} fail {err}")
            if not uploaded:
                for text in ("本地上传", "上传图片", "上传", "添加图片"):
                    try:
                        btn = page.locator(".ne-modal").get_by_text(text, exact=False).first
                        if await btn.is_visible(timeout=600):
                            async with page.expect_file_chooser(timeout=5_000) as fc:
                                await btn.click()
                            await (await fc.value).set_files(IMG)
                            log.append(f"modal btn {text}")
                            uploaded = True
                            break
                    except Exception as err:
                        log.append(f"btn {text} {err}")

        await page.wait_for_timeout(4000)
        for lab in ("确定", "确认", "完成", "使用"):
            try:
                b = page.locator(".ne-modal button").filter(
                    has_text=re.compile(rf"^{lab}$")
                ).first
                if await b.is_visible(timeout=600):
                    await b.click()
                    await page.wait_for_timeout(1000)
                    log.append(f"clicked {lab}")
            except Exception:
                pass

        editor_state = await page.evaluate(
            """() => {
              const ed = document.querySelector('.public-DraftEditor-content');
              return {
                textLen: (ed && ed.innerText || '').trim().length,
                imgCount: ed ? ed.querySelectorAll('img').length : -1,
                imgSrcs: ed ? [...ed.querySelectorAll('img')].map(i => i.src).slice(0,5) : [],
                footer: ((document.querySelector('.post-footer')||{}).innerText||'').slice(0,120),
              };
            }"""
        )

        # auto cover + publish
        try:
            await page.locator("label.cover-pic__radio").filter(
                has_text=re.compile(r"^自动$")
            ).first.click(timeout=3000)
            log.append("cover auto")
        except Exception as e:
            log.append(f"cover auto fail {e}")

        await pub._click_exact_footer_button(page, prefer_draft=False)
        await page.wait_for_timeout(2000)
        for _ in range(3):
            try:
                loc = page.locator(
                    ".ne-modal button.ne-button-color-primary, button:has-text('确定'), button:has-text('确认')"
                ).first
                if await loc.is_visible(timeout=800):
                    await loc.click()
                    await page.wait_for_timeout(1200)
            except Exception:
                break
        await page.wait_for_timeout(10000)

        hints = await page.evaluate(
            """() => {
              const texts=[];
              for (const el of document.querySelectorAll('body *')) {
                const t=(el.innerText||'').trim();
                if (!t || t.length>90) continue;
                if (/封面|声明|失败|成功|请|图片|发布/.test(t)) texts.push(t);
              }
              return [...new Set(texts)].slice(0,40);
            }"""
        )
        await page.screenshot(path=str(OUT.with_suffix(".png")), full_page=True)
        OUT.write_text(
            json.dumps(
                {
                    "log": log,
                    "editor_state": editor_state,
                    "hints": hints,
                    "posts": posts[-30:],
                    "url": page.url,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(
            "wrote",
            OUT,
            "imgs",
            editor_state.get("imgCount"),
            "url",
            page.url,
        )
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
