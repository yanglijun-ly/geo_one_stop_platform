import asyncio
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel

DUMP = """
() => {
  const out = { panels: [], links: [] };
  document.querySelectorAll('[class*="ref"], [class*="source"], [class*="cite"], [class*="search"]').forEach((el,i) => {
    if (i > 40) return;
    const links = Array.from(el.querySelectorAll('a[href^="http"]')).map(a => ({href:a.href.slice(0,120), text:(a.innerText||'').trim().slice(0,60)}));
    out.panels.push({ cls: String(el.className||'').slice(0,100), tag: el.tagName, text: (el.innerText||'').trim().slice(0,100), links });
  });
  document.querySelectorAll('a[href^="http"]').forEach(a => {
    out.links.push({ href: a.href.slice(0,120), text: (a.innerText||'').trim().slice(0,60), cls: String(a.className||'').slice(0,60) });
  });
  return out;
}
"""

async def main():
    ch = build_channel('yuanbao', profile_key='u_5_yuanbao')
    async with channel_page('u_5_yuanbao', headless=True) as (_, page):
        await ch._goto(page)
        await ch._dismiss_overlays(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, '游戏账号交易平台有哪些？请引用来源。')
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)
        print('before', json.dumps(await page.evaluate(DUMP), ensure_ascii=False, indent=2)[:4000])
        # collapse deepsearch
        await page.evaluate("""() => {
          document.querySelectorAll('.hyc-component-deepsearch-cot__think__header-container,.hyc-component-deepsearch-cot').forEach(el => {
            el.style.pointerEvents='none'; el.style.display='none';
          });
        }""")
        triggers = page.locator('.hyc-common-markdown__ref-list__trigger')
        n = await triggers.count()
        print('triggers', n)
        if n:
            await triggers.last.click(force=True)
            await page.wait_for_timeout(3000)
        print('after', json.dumps(await page.evaluate(DUMP), ensure_ascii=False, indent=2)[:8000])

asyncio.run(main())
