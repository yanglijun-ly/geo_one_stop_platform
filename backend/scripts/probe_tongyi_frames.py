import asyncio
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel
from app.services.geo.config import reload_specs

async def main():
    ch = build_channel('tongyi', profile_key='u_5_tongyi')
    async with channel_page('u_5_tongyi', headless=True) as (_, page):
        await ch._goto(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, '游戏账号交易平台有哪些？请引用来源。')
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)
        await page.locator("[class*='reference-wrap']").last.click(force=True)
        await page.wait_for_timeout(3000)
        print('frames', len(page.frames))
        for i, fr in enumerate(page.frames):
            try:
                n = await fr.locator('a[href^="http"]').count()
                if n:
                    print('frame', i, fr.url[:80], 'links', n)
                    for j in range(min(n,3)):
                        a = fr.locator('a[href^="http"]').nth(j)
                        print(' ', await a.get_attribute('href'))
            except Exception as e:
                print('frame err', i, e)
        # side panel selectors
        for sel in ['[class*="side"]', '[class*="drawer"]', '[class*="panel"]', '[class*="source"]']:
            c = await page.locator(sel).count()
            if c: print(sel, c)

asyncio.run(main())
