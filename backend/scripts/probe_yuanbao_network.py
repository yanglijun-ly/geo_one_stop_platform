import asyncio
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel

async def main():
    ch = build_channel('yuanbao', profile_key='u_5_yuanbao')
    urls = set()
    async with channel_page('u_5_yuanbao', headless=True) as (_, page):
        def on_resp(resp):
            try:
                if resp.request.resource_type in ('xhr', 'fetch') and resp.status == 200:
                    ct = resp.headers.get('content-type', '')
                    if 'json' in ct or 'text' in ct:
                        urls.add(resp.url[:200])
            except Exception:
                pass
        page.on('response', on_resp)
        await ch._goto(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, '游戏账号交易平台有哪些？请引用来源。')
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)
        html = await page.content()
        found = set(re.findall(r'https?://[a-zA-Z0-9._~:/?#\\[\\]@!$&\'()*+,;=%-]{8,200}', html))
        article = [u for u in found if not any(x in u for x in ('qq.com/obj','hunyuan','googletag','w3.org','svg','myqcloud','tencent.com/app'))]
        print('api urls', len(urls))
        for u in sorted(urls)[:20]:
            print(' ', u)
        print('html article urls', len(article))
        for u in sorted(article)[:25]:
            print(' ', u[:160])

asyncio.run(main())
