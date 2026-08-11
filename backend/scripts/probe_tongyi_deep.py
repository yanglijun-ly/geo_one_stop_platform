import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel
from app.services.geo.config import reload_specs

SCAN = """
() => {
  const urls = new Set();
  document.querySelectorAll('a[href]').forEach(a => urls.add(a.getAttribute('href')));
  document.querySelectorAll('*').forEach(el => {
    for (const a of el.attributes || []) {
      const v = (a.value||'').trim();
      if (/^https?:\\/\\//i.test(v) && v.length < 500) urls.add(v);
    }
  });
  return Array.from(urls).slice(0, 50);
}
"""


async def main() -> None:
    reload_specs()
    ch = build_channel("tongyi", profile_key="u_5_tongyi")
    async with channel_page("u_5_tongyi", headless=True) as (_, page):
        await ch._goto(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, "游戏账号交易平台有哪些？请引用来源。")
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)
        print("before", await page.evaluate(SCAN))
        for sel in [
            "[class*='search-content']",
            "[class*='reference-wrap']",
            "[class*='link-title']",
        ]:
            try:
                await page.locator(sel).last.click(force=True, timeout=2000)
            except Exception as exc:
                print("click", sel, exc)
        await page.wait_for_timeout(5000)
        print("after", await page.evaluate(SCAN))
        html = await page.locator("[class*='reference']").last.evaluate("el => el.outerHTML.slice(0,2000)")
        print("ref html", html)

asyncio.run(main())
