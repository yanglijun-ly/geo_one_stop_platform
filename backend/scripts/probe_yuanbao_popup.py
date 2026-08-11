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
        await ch._dismiss_overlays(page)
        # close auto-search guide
        try:
            await page.locator('.auto-search-guide-popup__button').click(timeout=2000)
        except Exception:
            pass
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, '游戏账号交易平台有哪些？请引用来源。')
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)
        titles = await page.evaluate("""() => Array.from(document.querySelectorAll('.hyc-component-deepsearch-cot__think__content__item__doc__title__text')).map(el => (el.innerText||'').trim())""")
        Path('data/probe_yuanbao_titles.json').write_text(json.dumps(titles, ensure_ascii=False, indent=2), encoding='utf-8')
        # click doc and wait popup
        popup_url = None
        try:
            async with page.expect_popup(timeout=5000) as pi:
                await page.evaluate("""() => { const d = document.querySelector('.hyc-component-deepsearch-cot__think__content__item__doc'); if (d) d.click(); }""")
            popup = await pi.value
            await popup.wait_for_load_state('domcontentloaded')
            popup_url = popup.url
            await popup.close()
        except Exception as exc:
            popup_url = f'err:{exc}'
        result = {'titles': titles, 'popup_url': popup_url}
        Path('data/probe_yuanbao_popup.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print('done', len(titles), popup_url)

asyncio.run(main())
