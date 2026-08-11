"""Probe TapTap creator publish entry and editor DOM."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from playwright.async_api import async_playwright

from app.services.browser import restore_context_state

PROFILE = r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\browser_profiles\publish_taptap_37"
OUT = Path(
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\taptap_editor_probe.json"
)
SHOT = Path(
    r"d:\workspace\pythonProject\geo_one_stop_platform\backend\data\screenshots\taptap_editor_probe.png"
)


async def dump_page(page, label: str) -> dict:
    return await page.evaluate(
        """(label) => {
          const links = [...document.querySelectorAll('a,button,[role=button],div')]
            .filter(el => {
              const t = (el.innerText || '').trim();
              const href = el.getAttribute('href') || '';
              return /发布|图文|长文|文章|帖子|动态|视频|创作/.test(t+href) && t.length < 40;
            })
            .slice(0, 60)
            .map(el => ({
              tag: el.tagName,
              text: (el.innerText || '').trim().slice(0, 40),
              href: el.getAttribute('href') || '',
              cls: String(el.className || '').slice(0, 80),
            }));
          // unique
          const seen = new Set();
          const uniq = [];
          for (const item of links) {
            const k = item.tag + '|' + item.text + '|' + item.href;
            if (seen.has(k)) continue;
            seen.add(k);
            uniq.push(item);
          }
          const inputs = [...document.querySelectorAll('input,textarea,[contenteditable=true]')]
            .slice(0, 30)
            .map(el => ({
              tag: el.tagName,
              type: el.getAttribute('type') || '',
              placeholder: el.getAttribute('placeholder') || '',
              contenteditable: el.getAttribute('contenteditable') || '',
              cls: String(el.className || '').slice(0, 80),
            }));
          return { label, url: location.href, title: document.title, links: uniq, inputs };
        }""",
        label,
    )


async def main() -> None:
    steps: list[dict] = []
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        await restore_context_state(ctx, "publish_taptap_37")
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        await page.goto(
            "https://www.taptap.cn/creator",
            wait_until="domcontentloaded",
            timeout=60_000,
        )
        await page.wait_for_timeout(3000)
        steps.append(await dump_page(page, "creator_home"))

        # click 发布
        clicked = False
        for sel in (
            "text=发布",
            "button:has-text('发布')",
            "a:has-text('发布')",
            "[class*=publish]:has-text('发布')",
        ):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=1500):
                    await loc.click(timeout=5_000)
                    clicked = True
                    break
            except Exception as e:
                steps.append({"click_err": sel, "err": str(e)[:200]})
        steps.append({"clicked_publish": clicked, "url": page.url})
        await page.wait_for_timeout(2500)
        steps.append(await dump_page(page, "after_publish_click"))

        # try choose 图文 / 长文 / 文章
        for text in ("图文", "长文", "文章", "帖子", "动态"):
            try:
                loc = page.locator(
                    f"text={text}, button:has-text('{text}'), a:has-text('{text}'), div:has-text('{text}')"
                ).first
                # more reliable
                loc = page.get_by_text(text, exact=True).first
                if await loc.is_visible(timeout=1000):
                    await loc.click(timeout=5_000)
                    steps.append({"chose": text, "url": page.url})
                    await page.wait_for_timeout(3000)
                    break
            except Exception as e:
                steps.append({"choose_err": text, "err": str(e)[:160]})

        # also try direct URLs commonly used
        candidates = [
            "https://www.taptap.cn/creator/editor",
            "https://www.taptap.cn/creator/moment/new",
            "https://www.taptap.cn/creator/article/new",
            "https://www.taptap.cn/creator/write",
            "https://www.taptap.cn/writing",
        ]
        # scrape hrefs from current page for editor-like paths
        hrefs = await page.evaluate(
            """() => [...document.querySelectorAll('a[href]')]
              .map(a => a.href)
              .filter(h => /editor|write|article|moment|post|create|publish|draft/i.test(h))
              .slice(0, 40)"""
        )
        steps.append({"editorish_hrefs": hrefs})

        for url in list(dict.fromkeys(hrefs + candidates))[:12]:
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                await page.wait_for_timeout(2500)
                info = await dump_page(page, f"goto:{url}")
                steps.append(info)
                # if looks like editor, screenshot and stop
                if info.get("inputs") and any(
                    i.get("placeholder")
                    or i.get("contenteditable") == "true"
                    or i.get("tag") == "TEXTAREA"
                    for i in info["inputs"]
                ):
                    await page.screenshot(path=str(SHOT), full_page=True)
                    steps.append({"editor_found": url})
                    break
            except Exception as e:
                steps.append({"goto_err": url, "err": str(e)[:200]})

        await page.screenshot(path=str(SHOT), full_page=True)
        OUT.write_text(json.dumps(steps, ensure_ascii=False, indent=2), encoding="utf-8")
        print("wrote", OUT)
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
