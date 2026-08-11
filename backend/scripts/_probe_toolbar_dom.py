"""Dump editor toolbar DOM to find image button."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

from app.services.browser import restore_context_state

PROFILE = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\browser_profiles\publish_netease_41"
EDITOR = "https://mp.163.com/subscribe_v4/index.html#/article-publish?wemediaId=W7690663108383322522"
OUT = Path(
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\netease_toolbar_dom.json"
)


async def main() -> None:
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        await restore_context_state(ctx, "publish_netease_41")
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(EDITOR, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(4000)
        data = await page.evaluate(
            """() => {
              const candidates = [
                '.ne-rich-editor-toolbar',
                '[class*=rich-editor-toolbar]',
                '[class*=Toolbar]',
                '[class*=toolbar]',
                '.public-DraftEditor-content',
              ];
              const found = {};
              for (const sel of candidates) {
                const el = document.querySelector(sel);
                if (!el) { found[sel] = null; continue; }
                found[sel] = {
                  cls: el.className,
                  childCount: el.children.length,
                  html: el.outerHTML.slice(0, 2500),
                };
              }
              // look near editor for sibling toolbar
              const ed = document.querySelector('.public-DraftEditor-content');
              let toolbarParent = null;
              if (ed) {
                let n = ed.parentElement;
                for (let i=0; i<6 && n; i++, n=n.parentElement) {
                  const t = n.querySelector('[class*=toolbar], [class*=Toolbar], [class*=tool-bar]');
                  if (t) { toolbarParent = {cls:n.className, toolCls:t.className, html:t.outerHTML.slice(0,3000)}; break; }
                }
              }
              // all elements with data-* hinting image
              const attrs = [];
              for (const el of document.querySelectorAll('[class*=image], [class*=Image], [class*=pic], [data-title], [title]')) {
                const title = el.getAttribute('title') || el.getAttribute('data-title') || '';
                const cls = String(el.className||'');
                if (/image|图片|pic|Photo|media/i.test(title+cls)) {
                  attrs.push({tag:el.tagName, title, cls:cls.slice(0,100)});
                }
                if (attrs.length > 50) break;
              }
              return {found, toolbarParent, attrs};
            }"""
        )
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print("wrote", OUT)
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
