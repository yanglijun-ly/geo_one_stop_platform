"""Probe picture-adder modal and complete image insert + publish."""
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
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\netease_picture_adder.json"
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
                k in resp.url
                for k in ("upload", "pic", "publish", "article", "cover", "material")
            ):
                try:
                    t = await resp.text()
                except Exception as e:
                    t = str(e)
                posts.append(
                    {"status": resp.status, "url": resp.url[:280], "body": t[:1500]}
                )

        page.on("response", on_response)
        await page.goto(EDITOR, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3500)
        await pub._dismiss_blocking_modals(page)

        await fill_first_visible(page, pub.title_selectors, "正文插图联调标题足够长")
        await pub._paste_netease_html(
            page, "<p>" + ("网易号正文插图联调内容。" * 18) + "</p>"
        )
        await page.locator(".public-DraftEditor-content").click()
        await page.wait_for_timeout(300)

        await page.locator('img.twoStatusIcon[src*="icon_image"]').first.click(
            timeout=5_000, force=True
        )
        await page.wait_for_timeout(1500)

        modal = await page.evaluate(
            """() => {
              const m = document.querySelector('.ne-modal.picture-adder')
                || document.querySelector('.picture-adder')
                || document.querySelector('.ne-modal');
              if (!m) return null;
              const inputs = [...m.querySelectorAll('input')].map(el => ({
                type: el.type, accept: el.accept || '', cls: el.className, id: el.id || ''
              }));
              const texts = [];
              const seen = new Set();
              for (const el of m.querySelectorAll('button,div,span,a,label')) {
                const t = (el.innerText || '').trim();
                if (!t || t.length > 30) continue;
                if (!/上传|本地|确定|确认|素材|图片|相册|电脑|添加|使用/.test(t)) continue;
                const k = t + '|' + el.className;
                if (seen.has(k)) continue;
                seen.add(k);
                texts.push({tag: el.tagName, cls: String(el.className||'').slice(0,80), text: t});
                if (texts.length >= 40) break;
              }
              return {cls: m.className, text: (m.innerText||'').slice(0,1000), inputs, texts};
            }"""
        )
        log.append("modal captured")

        # upload
        uploaded = False
        modal_root = page.locator(".ne-modal.picture-adder, .picture-adder, .ne-modal").first
        fi = modal_root.locator("input[type=file]")
        if await fi.count():
            await fi.first.set_input_files(IMG)
            uploaded = True
            log.append("modal file input")
        else:
            for text in ("本地上传", "上传图片", "上传", "添加图片", "电脑上传"):
                try:
                    btn = modal_root.get_by_text(text, exact=False).first
                    if not await btn.is_visible(timeout=600):
                        continue
                    async with page.expect_file_chooser(timeout=6_000) as fc:
                        await btn.click()
                    await (await fc.value).set_files(IMG)
                    uploaded = True
                    log.append(f"chooser via {text}")
                    break
                except Exception as e:
                    log.append(f"{text}: {e}")

        await page.wait_for_timeout(4000)
        # select uploaded image if needed, then confirm
        try:
            # click first selectable image in modal
            item = page.locator(
                ".ne-modal.picture-adder img, .picture-adder img, .ne-modal [class*=item] img"
            ).first
            if await item.is_visible(timeout=2000):
                await item.click()
                log.append("selected image item")
        except Exception as e:
            log.append(f"select fail {e}")

        for lab in ("确认", "确定", "完成", "使用"):
            try:
                b = page.locator(".ne-modal button").filter(
                    has_text=re.compile(rf"^{lab}$")
                ).first
                if await b.is_visible(timeout=800):
                    await b.click()
                    await page.wait_for_timeout(1200)
                    log.append(f"btn {lab}")
            except Exception:
                pass

        await page.wait_for_timeout(2000)
        editor_state = await page.evaluate(
            """() => {
              const ed = document.querySelector('.public-DraftEditor-content');
              return {
                textLen: (ed && ed.innerText || '').trim().length,
                imgCount: ed ? ed.querySelectorAll('img').length : -1,
                imgSrcs: ed ? [...ed.querySelectorAll('img')].map(i => i.src).slice(0,5) : [],
                footer: ((document.querySelector('.post-footer')||{}).innerText||'').slice(0,150),
                modalLeft: !!document.querySelector('.ne-modal.picture-adder, .ne-modal'),
              };
            }"""
        )

        try:
            await page.locator("label.cover-pic__radio").filter(
                has_text=re.compile(r"^自动$")
            ).first.click(timeout=3000)
            log.append("auto cover")
        except Exception as e:
            log.append(f"auto cover {e}")

        await pub._click_exact_footer_button(page, prefer_draft=False)
        await page.wait_for_timeout(2000)
        for _ in range(4):
            try:
                loc = page.locator(
                    ".ne-modal button.ne-button-color-primary, .ne-modal button:has-text('确认'), .ne-modal button:has-text('确定')"
                ).first
                if await loc.is_visible(timeout=700):
                    await loc.click()
                    await page.wait_for_timeout(1200)
                else:
                    break
            except Exception:
                break
        await page.wait_for_timeout(12000)

        hints = await page.evaluate(
            """() => {
              const texts=[];
              for (const el of document.querySelectorAll('body *')) {
                const t=(el.innerText||'').trim();
                if (!t || t.length>100) continue;
                if (/封面|声明|失败|成功|请|图片|发布/.test(t)) texts.push(t);
              }
              return [...new Set(texts)].slice(0,50);
            }"""
        )
        await page.screenshot(path=str(OUT.with_suffix(".png")), full_page=True)
        OUT.write_text(
            json.dumps(
                {
                    "log": log,
                    "uploaded": uploaded,
                    "modal": modal,
                    "editor_state": editor_state,
                    "hints": hints,
                    "posts": posts[-40:],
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
            "uploaded",
            uploaded,
            "imgs",
            editor_state.get("imgCount"),
            "url",
            page.url,
        )
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
