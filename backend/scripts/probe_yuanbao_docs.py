import asyncio
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel

DUMP = """
() => {
  const links = Array.from(document.querySelectorAll('a[href^="http"]')).map(a => ({
    href: a.href.slice(0,140), text: (a.innerText||'').trim().slice(0,80), cls: String(a.className||'').slice(0,60)
  }));
  const docs = Array.from(document.querySelectorAll('[class*="docs"], [class*="ref-list"], [class*="source"]')).slice(0,20).map(el => ({
    cls: String(el.className||'').slice(0,100), text: (el.innerText||'').trim().slice(0,120), links: el.querySelectorAll('a[href^="http"]').length
  }));
  return { linkCount: links.length, links: links.slice(0,20), docs };
}
"""

async def main():
    ch = build_channel('yuanbao', profile_key='u_5_yuanbao')
    async with channel_page('u_5_yuanbao', headless=True) as (_, page):
        await ch._goto(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, '游戏账号交易平台有哪些？请引用来源。')
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)
        for sel in [
            "text=/找到了\\s*\\d+\\s*篇/",
            ".hyc-component-deepsearch-cot__think__content__item__docs__number",
            ".hyc-common-markdown__ref-list__trigger >> visible=true",
            "div.hyc-content-md .hyc-common-markdown__ref-list__trigger",
        ]:
            try:
                loc = page.locator(sel).last
                if await loc.count() > 0 and await loc.is_visible(timeout=1000):
                    print('click', sel)
                    await loc.click(force=True, timeout=2000)
                    await page.wait_for_timeout(2500)
                    d = await page.evaluate(DUMP)
                    print(json.dumps(d, ensure_ascii=False, indent=2)[:5000])
            except Exception as exc:
                print('fail', sel, str(exc)[:100])

asyncio.run(main())
