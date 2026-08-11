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
        data = await page.evaluate("""() => {
          const md = Array.from(document.querySelectorAll('div.hyc-content-md')).pop();
          if (!md) return { err: 'no md' };
          return {
            text: (md.innerText||'').slice(0,500),
            html: md.innerHTML.slice(0,4000),
            links: Array.from(md.querySelectorAll('a')).map(a => ({href:a.href, text:(a.innerText||'').slice(0,80)})),
            allAttrs: Array.from(md.querySelectorAll('*')).flatMap(el => Array.from(el.attributes||[]).map(a => a.value)).filter(v => /^https?:\\/\\//.test(v)).slice(0,30)
          };
        }""")
        print(json.dumps(data, ensure_ascii=False, indent=2)[:10000])

asyncio.run(main())
