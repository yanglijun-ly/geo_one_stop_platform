"""Probe TapTap topic/moment editor fields and submit buttons."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

from app.services.browser import restore_context_state
from app.services.publish.dom_utils import fill_first_visible, paste_html

PROFILE = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\browser_profiles\publish_taptap_37"
OUT = Path(
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\taptap_topic_probe.json"
)


async def main() -> None:
    data: dict = {}
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        await restore_context_state(ctx, "publish_taptap_37")
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        for kind, url in (
            ("moment", "https://www.taptap.cn/creator/edit?type=moment"),
            ("topic", "https://www.taptap.cn/creator/edit?type=topic"),
        ):
            await page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            await page.wait_for_timeout(3500)
            info = await page.evaluate(
                """() => {
                  const texts = [];
                  for (const el of document.querySelectorAll('button,a,div,span')) {
                    const t = (el.innerText || '').trim();
                    if (!t || t.length > 24) continue;
                    if (/发布|草稿|保存|预览|定时|确认|提交/.test(t)) {
                      texts.push({
                        tag: el.tagName,
                        text: t,
                        cls: String(el.className||'').slice(0,90),
                        disabled: !!(el.disabled || (el.getAttribute('aria-disabled')==='true')),
                      });
                    }
                  }
                  const seen = new Set();
                  const uniq = [];
                  for (const item of texts) {
                    const k = item.tag+'|'+item.text+'|'+item.cls.slice(0,40);
                    if (seen.has(k)) continue;
                    seen.add(k);
                    uniq.push(item);
                    if (uniq.length >= 50) break;
                  }
                  const title = document.querySelector('input[placeholder*=\"标题\"], input.tap-input-base__input');
                  const editor = document.querySelector('.tap-editor, [contenteditable=true]');
                  return {
                    url: location.href,
                    titlePh: title && title.placeholder,
                    editorCls: editor && editor.className,
                    editorText: editor && (editor.innerText||'').slice(0,40),
                    buttons: uniq,
                    bodyHtml: (document.body.innerText||'').slice(0,500),
                  };
                }"""
            )
            # try fill briefly
            title_ok = await fill_first_visible(
                page,
                (
                    "input[placeholder*='有意义的标题']",
                    "input[placeholder*='标题']",
                    "input.tap-input-base__input[type=text]",
                ),
                "探测标题足够长一二三",
            )
            body_ok = await paste_html(
                page,
                (
                    ".tap-editor[contenteditable='true']",
                    ".tap-editor",
                    "div[contenteditable='true']",
                ),
                "<p>TapTap 发文探测正文段落一。</p><p>段落二。</p>",
            )
            await page.wait_for_timeout(1000)
            info["fill"] = {"title_ok": title_ok, "body_ok": body_ok}
            data[kind] = info
            await page.screenshot(
                path=str(OUT.with_name(f"taptap_{kind}_probe.png")),
                full_page=True,
            )

        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print("wrote", OUT)
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
