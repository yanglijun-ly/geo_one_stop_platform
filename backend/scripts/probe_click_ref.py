import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel
from app.services.geo.config import reload_specs

async def test(channel: str, clicks: list[str]) -> None:
    reload_specs()
    pk = f"u_5_{channel}"
    ch = build_channel(channel, profile_key=pk)
    async with channel_page(pk, headless=True) as (_, page):
        await ch._goto(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, "游戏账号交易平台有哪些？请引用来源。")
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=3500)
        for sel in clicks:
            try:
                loc = page.locator(sel).last
                if await loc.is_visible(timeout=1000):
                    await loc.click(timeout=2000)
                    await page.wait_for_timeout(1500)
            except Exception as exc:
                print("click fail", sel, exc)
        links = await page.evaluate(
            "() => Array.from(document.querySelectorAll('a[href^=\"http\"]')).map(a => ({href: a.href.slice(0,140), text: (a.innerText||'').trim().slice(0,80)}))"
        )
        print(channel, "links", len(links))
        print(json.dumps(links[:8], ensure_ascii=False, indent=2))

if __name__ == "__main__":
    asyncio.run(test("tongyi", ["[class*='reference-wrap']", "[class*='link-title']"]))
    asyncio.run(test("yuanbao", [".hyc-common-markdown__ref-list__trigger"]))
