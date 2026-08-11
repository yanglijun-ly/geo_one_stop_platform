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
        # get last answer block ref trigger attrs
        info = await page.evaluate("""() => {
          const answer = Array.from(document.querySelectorAll('div.hyc-content-md')).pop();
          const triggers = answer ? Array.from(answer.querySelectorAll('.hyc-common-markdown__ref-list__trigger')) : [];
          return triggers.map(t => ({
            html: t.outerHTML.slice(0,500),
            attrs: Array.from(t.attributes).map(a => a.name+'='+a.value),
            parentHtml: t.parentElement ? t.parentElement.outerHTML.slice(0,800) : ''
          }));
        }""")
        print('triggers in answer', json.dumps(info, ensure_ascii=False, indent=2)[:6000])
        # JS click first visible trigger in last answer
        await page.evaluate("""() => {
          const answer = Array.from(document.querySelectorAll('div.hyc-content-md')).pop();
          const t = answer && answer.querySelector('.hyc-common-markdown__ref-list__trigger');
          if (t) t.click();
        }""")
        await page.wait_for_timeout(2500)
        pop = await page.evaluate("""() => {
          const sels = ['[class*="ref-list"]','[class*="RefList"]','[class*="popover"]','[class*="tooltip"]','[class*="dropdown"]'];
          const out = [];
          for (const sel of sels) document.querySelectorAll(sel).forEach(el => {
            const links = Array.from(el.querySelectorAll('a[href^="http"]')).length;
            if (links || (el.innerText||'').length > 20) out.push({cls:String(el.className).slice(0,100), text:(el.innerText||'').slice(0,200), links});
          });
          return out.slice(0,15);
        }""")
        print('after trigger', json.dumps(pop, ensure_ascii=False, indent=2))

asyncio.run(main())
