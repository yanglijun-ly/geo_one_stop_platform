import asyncio
import json
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel

async def main():
    ch = build_channel('yuanbao', profile_key='u_5_yuanbao')
    bodies = []
    async with channel_page('u_5_yuanbao', headless=True) as (_, page):
        async def on_resp(resp):
            try:
                url = resp.url
                if any(k in url for k in ('chat', 'conversation', 'completions', 'stream', 'aigc', 'agent')):
                    if resp.request.resource_type in ('xhr', 'fetch', 'eventsource'):
                        text = await resp.text()
                        if text and len(text) < 500000:
                            bodies.append({'url': url[:200], 'len': len(text), 'sample': text[:2000]})
            except Exception:
                pass
        page.on('response', on_resp)
        await ch._goto(page)
        await ch._dismiss_overlays(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, '游戏账号交易平台有哪些？请引用来源。')
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)
        urls_in_bodies = set()
        for b in bodies:
            for u in re.findall(r'https?://[^\\s"\'<>\\\\]{8,200}', b['sample']):
                if 'qq.com' not in u and 'tencent' not in u:
                    urls_in_bodies.add(u)
        out = {'bodies': bodies[:15], 'urls': sorted(urls_in_bodies)[:30]}
        Path('data/probe_yuanbao_stream.json').write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
        print('bodies', len(bodies), 'urls', len(urls_in_bodies))

asyncio.run(main())
