import asyncio
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel

async def main():
    ch = build_channel('yuanbao', profile_key='u_5_yuanbao')
    async with channel_page('u_5_yuanbao', headless=True) as (_, page):
        await ch._goto(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, '游戏账号交易平台有哪些？请引用来源。')
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)
        # unfold docs
        await page.evaluate("""() => {
          document.querySelectorAll('.hyc-component-deepsearch-cot__think__content__item__docs__fold').forEach(el => el.classList.remove('hyc-component-deepsearch-cot__think__content__item__docs__fold'));
        }""")
        await page.wait_for_timeout(500)
        # click first doc via JS
        await page.evaluate("""() => {
          const doc = document.querySelector('.hyc-component-deepsearch-cot__think__content__item__doc');
          if (doc) doc.click();
        }""")
        await page.wait_for_timeout(3000)
        html = await page.evaluate("""() => {
          const pop = document.querySelector('[class*="popup"], [class*="drawer"], [class*="panel"], [class*="side"]');
          const links = Array.from(document.querySelectorAll('a[href^="http"]')).map(a => ({href:a.href.slice(0,140), text:(a.innerText||'').slice(0,80)}));
          return { popCls: pop ? String(pop.className).slice(0,120) : null, popText: pop ? (pop.innerText||'').slice(0,300) : null, links: links.slice(0,20) };
        }""")
        print(json.dumps(html, ensure_ascii=False, indent=2))

asyncio.run(main())
