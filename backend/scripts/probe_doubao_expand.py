"""Expand doubao reference UI and dump links."""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel
from app.services.geo.config import reload_specs

QUESTION = "游戏账号交易平台有哪些？请列举并引用来源。"

SCAN_JS = """
() => {
  const out = { blocks: [], links: [] };
  document.querySelectorAll('[data-testid="message-block-container"]').forEach((box, idx) => {
    const links = Array.from(box.querySelectorAll('a[href^="http"]')).map(a => ({
      href: a.href.slice(0,160), text: (a.innerText||'').trim().slice(0,60), testid: a.getAttribute('data-testid')||''
    }));
    const texts = (box.innerText||'').split('\\n').filter(Boolean).slice(0,8);
    out.blocks.push({ idx, linkCount: links.length, texts, links: links.slice(0,8) });
  });
  document.querySelectorAll('a[href^="http"]').forEach((a) => {
    out.links.push({ href: a.href.slice(0,160), text: (a.innerText||'').trim().slice(0,60), testid: a.getAttribute('data-testid')||'', cls: String(a.className||'').slice(0,60) });
  });
  out.links = out.links.slice(-40);
  return out;
}
"""


async def main() -> None:
    reload_specs()
    ch = build_channel("doubao", profile_key="u_5_doubao")
    async with channel_page("u_5_doubao", headless=True) as (_, page):
        await ch._goto(page)
        if not (await ch._detect_login(page)).logged_in:
            print("not logged in")
            return
        await ch._dismiss_overlays(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, QUESTION)
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=3500)

        print("=== before expand ===")
        print(json.dumps(await page.evaluate(SCAN_JS), ensure_ascii=False, indent=2))

        # doubao 常见：回答下方「参考资料」条
        for sel in [
            "[data-testid*='reference']",
            "[class*='reference']",
            "text=/\\d+\\s*篇/",
            "text=/参考/",
            "text=/来源/",
        ]:
            try:
                loc = page.locator(sel).last
                if await loc.is_visible(timeout=500):
                    print("click:", sel)
                    await loc.click(timeout=2000)
                    await page.wait_for_timeout(1200)
            except Exception:
                pass

        print("=== after expand ===")
        print(json.dumps(await page.evaluate(SCAN_JS), ensure_ascii=False, indent=2))
        cites = await ch._read_citations(page)
        print("citations:", len(cites))
        for c in cites:
            print(c)


if __name__ == "__main__":
    asyncio.run(main())
