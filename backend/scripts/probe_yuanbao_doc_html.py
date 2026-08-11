import asyncio
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel

INSPECT = """
() => {
  const docs = document.querySelector('.hyc-component-deepsearch-cot__think__content__item__docs');
  if (!docs) return { err: 'no docs' };
  const items = Array.from(docs.querySelectorAll('*')).slice(0, 30).map(el => ({
    tag: el.tagName, cls: String(el.className||'').slice(0,80),
    text: (el.innerText||'').trim().slice(0,100),
    href: el.getAttribute('href')||'',
    dataUrl: el.getAttribute('data-url')||el.getAttribute('data-href')||'',
    attrs: Array.from(el.attributes||[]).slice(0,8).map(a => a.name+'='+a.value.slice(0,80))
  }));
  return { html: docs.outerHTML.slice(0,3000), items };
}
"""

async def main():
    ch = build_channel('yuanbao', profile_key='u_5_yuanbao')
    async with channel_page('u_5_yuanbao', headless=True) as (_, page):
        await ch._goto(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, '游戏账号交易平台有哪些？请引用来源。')
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)
        print(json.dumps(await page.evaluate(INSPECT), ensure_ascii=False, indent=2)[:8000])
        # click first doc child
        try:
            doc = page.locator('.hyc-component-deepsearch-cot__think__content__item__docs > *').first
            if await doc.count():
                print('click doc child', await doc.inner_text())
                await doc.click(force=True)
                await page.wait_for_timeout(2000)
                links = await page.evaluate("() => Array.from(document.querySelectorAll('a[href^=\"http\"]')).map(a=>a.href).slice(0,15)")
                print('links after doc click', links)
        except Exception as exc:
            print('doc click fail', exc)

asyncio.run(main())
