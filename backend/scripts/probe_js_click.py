import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel
from app.services.geo.config import reload_specs

JS_CLICK = """
async (selectors) => {
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  for (const sel of selectors) {
    const nodes = Array.from(document.querySelectorAll(sel));
    const el = nodes[nodes.length - 1];
    if (el) { el.click(); await sleep(1200); }
  }
  const links = Array.from(document.querySelectorAll('a[href^="http"]')).map(a => ({
    href: a.href,
    text: (a.innerText||'').trim().slice(0,100),
    cls: String(a.className||'').slice(0,80),
  }));
  const dataLinks = [];
  document.querySelectorAll('[data-url],[data-href],[data-link],[data-jump-url]').forEach(el => {
    const url = el.getAttribute('data-url')||el.getAttribute('data-href')||el.getAttribute('data-link')||el.getAttribute('data-jump-url');
    if (url && /^https?:/i.test(url)) dataLinks.push({url, tag: el.tagName, cls: String(el.className||'').slice(0,80)});
  });
  return { links: links.slice(-40), dataLinks: dataLinks.slice(0, 20) };
}
"""


async def one(channel: str, selectors: list[str]) -> None:
    reload_specs()
    pk = f"u_5_{channel}"
    ch = build_channel(channel, profile_key=pk)
    async with channel_page(pk, headless=True) as (_, page):
        await ch._goto(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, "游戏账号交易平台有哪些？请引用来源。")
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)
        result = await page.evaluate(JS_CLICK, selectors)
        print("===", channel, "===")
        print(json.dumps(result, ensure_ascii=False, indent=2)[:8000])

async def main() -> None:
    await one("tongyi", ["[class*='reference-wrap']", "[class*='link-title']"])
    await one("yuanbao", [".hyc-common-markdown__ref-list__trigger"])

if __name__ == "__main__":
    asyncio.run(main())
