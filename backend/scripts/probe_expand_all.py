import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel
from app.services.geo.config import reload_specs

QUESTION = "游戏账号交易平台有哪些？请列举并引用来源。"

FULL_SCAN = """
() => {
  const out = { toggles: [], refLike: [], links: [] };
  document.querySelectorAll('button, [role="button"], div, span, a').forEach((el) => {
    const text = (el.innerText||'').trim();
    if (text && text.length < 40 && /参考|来源|资料|搜索|引用|网页|篇/.test(text)) {
      out.toggles.push({ tag: el.tagName, text, cls: String(el.className||'').slice(0,80) });
    }
  });
  ['[class*="reference"]','[class*="Reference"]','[class*="source"]','[class*="search"]','[class*="cite"]'].forEach(sel => {
    document.querySelectorAll(sel).forEach((el,i)=>{ if(i<10) out.refLike.push({sel, tag:el.tagName, cls:String(el.className||'').slice(0,80), text:(el.innerText||'').trim().slice(0,80), links: el.querySelectorAll('a[href^="http"]').length}); });
  });
  document.querySelectorAll('a[href^="http"]').forEach(a=>{
    out.links.push({href:a.href.slice(0,140), text:(a.innerText||'').trim().slice(0,60), cls:String(a.className||'').slice(0,60)});
  });
  out.toggles = out.toggles.slice(0,20);
  out.links = out.links.slice(-30);
  return out;
}
"""


async def main(channel: str) -> None:
    reload_specs()
    pk = f"u_5_{channel}"
    ch = build_channel(channel, profile_key=pk)
    async with channel_page(pk, headless=True) as (_, page):
        await ch._goto(page)
        if not (await ch._detect_login(page)).logged_in:
            print('not logged in'); return
        await ch._start_new_chat(page)
        # try enable web search buttons
        for sel in ['text=联网', 'text=深度思考', 'text=搜索', '[class*="network"]', '[class*="search"]']:
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=800):
                    await loc.click(timeout=1500)
                    await page.wait_for_timeout(500)
            except Exception:
                pass
        await ch._enable_web_search(page)
        await ch._fill_and_send(page, QUESTION)
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=3500)
        print('before:', json.dumps(await page.evaluate(FULL_SCAN), ensure_ascii=False, indent=2))
        for sel in ['text=/\\d+\\s*篇/', 'text=/参考/', 'text=/来源/', '[class*="reference"]', '[class*="ref-list"]', '.hyc-common-markdown__ref-list__trigger']:
            try:
                loc = page.locator(sel).last
                if await loc.is_visible(timeout=600):
                    print('click', sel)
                    await loc.click(timeout=2000)
                    await page.wait_for_timeout(1000)
            except Exception:
                pass
        print('after:', json.dumps(await page.evaluate(FULL_SCAN), ensure_ascii=False, indent=2))
        print('cites', len(await ch._read_citations(page)))

if __name__ == '__main__':
    asyncio.run(main(sys.argv[1] if len(sys.argv)>1 else 'tongyi'))
