"""Probe editor toolbar image insert + then cover/publish."""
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
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\netease_toolbar_img.json"
)


async def main() -> None:
    pub = NeteasePublisher()
    posts: list[dict] = []
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        await restore_context_state(ctx, "publish_netease_41")
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        async def on_response(resp):
            if resp.request.method in {"POST", "PUT"}:
                u = resp.url
                if any(
                    k in u
                    for k in ("upload", "pic", "publish", "article", "material", "cover")
                ):
                    try:
                        t = await resp.text()
                    except Exception as e:
                        t = str(e)
                    posts.append(
                        {"status": resp.status, "url": u[:260], "body": t[:1000]}
                    )

        page.on("response", on_response)
        await page.goto(EDITOR, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3500)
        await pub._dismiss_blocking_modals(page)

        await fill_first_visible(page, pub.title_selectors, "工具栏插图联调标题足够长")
        await pub._paste_netease_html(
            page, "<p>" + ("正文工具栏插图联调内容。" * 20) + "</p>"
        )
        await page.wait_for_timeout(800)

        # toolbar image button candidates
        toolbar_info = await page.evaluate(
            """() => {
              const bar = document.querySelector('.ne-rich-editor-toolbar, [class*=toolbar], .DraftEditor-editorContainer')?.parentElement;
              const nodes = [...document.querySelectorAll('button, [role=button], span, div, i, svg')];
              const hits = [];
              for (const el of nodes) {
                const title = el.getAttribute('title') || '';
                const aria = el.getAttribute('aria-label') || '';
                const cls = el.className || '';
                const t = (el.innerText || '').trim();
                if (/图片|image|Image/.test(title+aria+cls+t) && String(cls).length < 80) {
                  hits.push({tag:el.tagName, title, aria, cls:String(cls).slice(0,80), text:t.slice(0,20)});
                }
                if (hits.length > 40) break;
              }
              return hits;
            }"""
        )

        inserted = False
        insert_log: list[str] = []
        for sel in (
            "button[title*='图片']",
            "[title*='图片']",
            "[aria-label*='图片']",
            ".ne-rich-editor-toolbar [class*=image]",
            ".ne-rich-editor-toolbar [class*=Image]",
            "button:has(svg)",
        ):
            try:
                loc = page.locator(sel).first
                if not await loc.is_visible(timeout=600):
                    continue
                insert_log.append(f"click {sel}")
                # may open modal or file chooser
                try:
                    async with page.expect_file_chooser(timeout=3_000) as fc:
                        await loc.click(timeout=3_000)
                    chooser = await fc.value
                    await chooser.set_files(IMG)
                    insert_log.append("filechooser ok")
                    inserted = True
                    break
                except Exception:
                    await loc.click(timeout=3_000)
                    await page.wait_for_timeout(1500)
                    # modal?
                    modal_text = await page.evaluate(
                        """() => {
                          const m = document.querySelector('.ne-modal');
                          return m ? (m.innerText||'').slice(0,400) : '';
                        }"""
                    )
                    insert_log.append(f"modal:{modal_text[:120]}")
                    fi = page.locator(".ne-modal input[type=file]")
                    if await fi.count():
                        await fi.first.set_input_files(IMG)
                        insert_log.append("modal input ok")
                        inserted = True
                        break
                    for text in ("本地上传", "上传图片", "上传", "添加"):
                        try:
                            btn = page.locator(".ne-modal").get_by_text(text).first
                            if await btn.is_visible(timeout=500):
                                async with page.expect_file_chooser(timeout=4_000) as fc:
                                    await btn.click()
                                await (await fc.value).set_files(IMG)
                                insert_log.append(f"modal {text} ok")
                                inserted = True
                                break
                        except Exception as e:
                            insert_log.append(f"modal {text} fail:{e}")
                    if inserted:
                        break
            except Exception as e:
                insert_log.append(f"err {sel}:{e}")

        await page.wait_for_timeout(3000)
        for lab in ("确定", "确认", "完成", "使用"):
            try:
                b = page.locator(".ne-modal button").filter(
                    has_text=re.compile(rf"^{lab}$")
                ).first
                if await b.is_visible(timeout=600):
                    await b.click()
                    await page.wait_for_timeout(1000)
            except Exception:
                pass

        editor_state = await page.evaluate(
            """() => {
              const ed = document.querySelector('.public-DraftEditor-content')
                || document.querySelector('[contenteditable=true]');
              return {
                textLen: (ed && ed.innerText || '').trim().length,
                imgCount: ed ? ed.querySelectorAll('img').length : -1,
                imgSrcs: ed ? [...ed.querySelectorAll('img')].map(i => i.src).slice(0, 5) : [],
                footer: (document.querySelector('.post-footer')||{}).innerText || ''
              };
            }"""
        )

        # try auto cover + publish
        try:
            await page.locator("label.cover-pic__radio").filter(
                has_text=re.compile(r"^自动$")
            ).first.click(timeout=3000)
        except Exception:
            pass
        await page.wait_for_timeout(500)
        await pub._click_exact_footer_button(page, prefer_draft=False)
        await page.wait_for_timeout(2000)
        for sel in (
            "button:has-text('确定')",
            "button:has-text('确认')",
            ".ne-modal button.ne-button-color-primary",
        ):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=600):
                    txt = (await loc.inner_text()).strip()
                    # don't confirm error dialogs blindly if it's the body image warning? actually need dismiss
                    await loc.click()
                    await page.wait_for_timeout(1000)
                    insert_log.append(f"confirm {txt}")
            except Exception:
                pass
        await page.wait_for_timeout(8000)

        hints = await page.evaluate(
            """() => {
              const texts = [];
              for (const el of document.querySelectorAll('body *')) {
                const t = (el.innerText || '').trim();
                if (!t || t.length > 80) continue;
                if (/封面|声明|失败|成功|请|图片|字/.test(t)) texts.push(t);
              }
              return [...new Set(texts)].slice(0, 40);
            }"""
        )
        await page.screenshot(path=str(OUT.with_suffix(".png")), full_page=True)
        OUT.write_text(
            json.dumps(
                {
                    "toolbar_info": toolbar_info,
                    "insert_log": insert_log,
                    "inserted": inserted,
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
        print("wrote", OUT, "inserted", inserted, "imgs", editor_state.get("imgCount"))
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
