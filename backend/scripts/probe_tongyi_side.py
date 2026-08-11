import asyncio
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel
from app.services.geo.config import reload_specs

JS = """
() => {
  const out = [];
  document.querySelectorAll('[class*="side"], [class*="source"], [class*="reference"]').forEach((el, i) => {
    if (i > 30) return;
    const links = Array.from(el.querySelectorAll('a[href^="http"]')).map(a => a.href);
    const text = (el.innerText||'').trim().slice(0, 200);
    if (links.length || /http/.test(text)) {
      out.push({ cls: String(el.className||'').slice(0,80), links: links.slice(0,5), text });
    }
  });
  return out;
}
"""

async def main():
    ch = build_channel('tongyi', profile_key='u_5_tongyi')
    async with channel_page('u_5_tongyi', headless=True) as (_, page):
        await ch._goto(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, '游戏账号交易平台有哪些？请引用来源。')
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)
        await page.locator("[class*='reference-wrap']").last.click(force=True)
        await page.wait_for_timeout(4000)
        data = await page.evaluate(JS)
        print(json.dumps(data, ensure_ascii=False, indent=2)[:10000])

asyncio.run(main())
