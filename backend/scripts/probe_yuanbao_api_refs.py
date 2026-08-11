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
    captured = []
    async with channel_page('u_5_yuanbao', headless=True) as (_, page):
        async def on_resp(resp):
            try:
                url = resp.url
                if 'yuanbao.tencent.com/api' in url and resp.status == 200:
                    ct = resp.headers.get('content-type', '')
                    if 'json' in ct or 'text' in ct:
                        text = await resp.text()
                        if any(k in text.lower() for k in ('url', 'link', 'reference', 'cite', 'doc')):
                            captured.append({'url': url[:220], 'text': text[:8000]})
            except Exception:
                pass
        page.on('response', on_resp)
        await ch._goto(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, '游戏账号交易平台有哪些？请引用来源。')
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)
        refs = []
        for item in captured:
            for m in re.finditer(r'"url"\s*:\s*"(https?://[^"]+)"', item['text']):
                refs.append(m.group(1))
            for m in re.finditer(r'"link"\s*:\s*"(https?://[^"]+)"', item['text']):
                refs.append(m.group(1))
        out = {'captured': [{'url': c['url'], 'len': len(c['text'])} for c in captured], 'refs': sorted(set(refs))[:40]}
        Path('data/probe_yuanbao_api_refs.json').write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
        print('captured', len(captured), 'refs', len(set(refs)))

asyncio.run(main())
