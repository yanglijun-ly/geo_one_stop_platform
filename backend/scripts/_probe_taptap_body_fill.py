"""Compare TapTap body fill methods: insertHTML vs ClipboardEvent vs keyboard."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

from app.services.browser import restore_context_state
from app.services.publish.taptap import TapTapPublisher

PROFILE = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\browser_profiles\publish_taptap_37"
OUT = Path(
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\taptap_body_fill.json"
)


async def editor_info(page):
    return await page.evaluate(
        """() => {
          const el = document.querySelector('.tap-editor[contenteditable=true], .ProseMirror, [contenteditable=true]');
          if (!el) return null;
          return {
            cls: String(el.className||'').slice(0,120),
            tag: el.tagName,
            len: (el.innerText||'').trim().length,
            text: (el.innerText||'').trim().slice(0,80),
            html: (el.innerHTML||'').slice(0,120),
          };
        }"""
    )


async def try_publish(page, posts):
    before = len(posts)
    pub = TapTapPublisher()
    await pub._click_editor_publish(page)
    await page.wait_for_timeout(2500)
    try:
        d = page.get_by_text("直接发布", exact=True).first
        if await d.is_visible(timeout=1000):
            await d.click()
            await page.wait_for_timeout(2000)
    except Exception:
        pass
    return posts[before:]


async def main() -> None:
    posts: list[dict] = []
    results = {}
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1400, "height": 900}
        )
        await restore_context_state(ctx, "publish_taptap_37")
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        async def on_resp(resp):
            if resp.request.method != "POST":
                return
            u = resp.url
            if "create-topic" not in u and "moment" not in u:
                return
            if "qiniu" in u:
                return
            try:
                text = await resp.text()
            except Exception as e:
                text = str(e)
            posts.append({"url": u[:200], "status": resp.status, "body": (text or "")[:400]})

        page.on("response", on_resp)
        pub = TapTapPublisher()

        for method in ("clipboard", "keyboard", "inserthtml"):
            posts.clear()
            await page.goto(
                "https://www.taptap.cn/creator/edit?type=topic",
                wait_until="domcontentloaded",
                timeout=60_000,
            )
            await page.wait_for_timeout(2500)
            await pub._dismiss_editor_dialogs(page, prefer_fresh=True)
            # title
            await page.locator("input[placeholder*='标题']").first.fill(
                f"正文写入法{method}"
            )
            editor = page.locator(
                ".tap-editor[contenteditable='true'], .ProseMirror, [contenteditable='true']"
            ).first
            await editor.click()
            await page.wait_for_timeout(300)
            html = "<p>这是一段真正的正文内容，用来验证编辑器是否识别。</p><p>第二段内容也要有。</p>"
            plain = "这是一段真正的正文内容，用来验证编辑器是否识别。第二段内容也要有。"

            if method == "clipboard":
                ok = await page.evaluate(
                    """(html) => {
                      const el = document.querySelector('.tap-editor[contenteditable=true], .ProseMirror, [contenteditable=true]');
                      if (!el) return false;
                      el.focus();
                      try { document.execCommand('selectAll', false); } catch(e) {}
                      const dt = new DataTransfer();
                      dt.setData('text/html', html);
                      dt.setData('text/plain', el.innerText || '');
                      const plain = html.replace(/<[^>]+>/g, '');
                      dt.setData('text/plain', plain);
                      el.dispatchEvent(new ClipboardEvent('paste', {
                        bubbles: true, cancelable: true, clipboardData: dt
                      }));
                      return (el.innerText||'').trim().length > 5;
                    }""",
                    html,
                )
            elif method == "keyboard":
                await page.keyboard.press("Control+A")
                await page.keyboard.type(plain, delay=10)
                ok = True
            else:
                ok = await page.evaluate(
                    """(html) => {
                      const el = document.querySelector('.tap-editor[contenteditable=true], .ProseMirror, [contenteditable=true]');
                      if (!el) return false;
                      el.focus();
                      try { document.execCommand('selectAll', false); } catch(e) {}
                      document.execCommand('insertHTML', false, html);
                      return (el.innerText||'').trim().length > 5;
                    }""",
                    html,
                )

            await page.wait_for_timeout(1500)
            info = await editor_info(page)
            # blur to trigger model sync
            await page.locator("input[placeholder*='标题']").first.click()
            await page.wait_for_timeout(800)
            await editor.click()
            await page.wait_for_timeout(500)
            pub_res = await try_publish(page, posts)
            results[method] = {
                "fill_ok": ok,
                "editor": info,
                "publish_apis": pub_res,
                "url": page.url,
                "footer": await page.evaluate(
                    "() => (document.querySelector('.config-bottom')||{}).innerText||''"
                ),
            }
            print(method, "apis", len(pub_res), "body", (pub_res[-1]["body"] if pub_res else None))

        OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print("wrote", OUT)
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
