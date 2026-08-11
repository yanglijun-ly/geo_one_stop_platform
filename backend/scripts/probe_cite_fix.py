"""Probe citation extraction with force/JS click for doubao/yuanbao/tongyi."""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel
from app.services.geo.config import reload_specs

QUESTION = "游戏账号交易平台有哪些？请列举并引用来源。"

EXTRACT_JS = """
() => {
  const urls = new Map();
  const add = (url, title) => {
    if (!url || !/^https?:\\/\\//i.test(url)) return;
    if (url.length > 800) return;
    const host = (() => { try { return new URL(url).hostname; } catch { return ''; } })();
    if (!host || /alicdn|qianwen\\.com|yuanbao\\.tencent|doubao\\.com|g\\.alicdn|zimgs\\.cn|myquark/.test(host)) return;
    if (!urls.has(url)) urls.set(url, title || '');
  };
  document.querySelectorAll('a[href]').forEach(a => add(a.href, (a.innerText||'').trim().slice(0,120)));
  document.querySelectorAll('[data-url],[data-href],[data-link],[data-jump-url]').forEach(el => {
    const u = el.getAttribute('data-url')||el.getAttribute('data-href')||el.getAttribute('data-link')||el.getAttribute('data-jump-url');
    add(u, (el.innerText||'').trim().slice(0,120));
  });
  document.querySelectorAll('*').forEach(el => {
    for (const a of el.attributes || []) {
      const v = (a.value||'').trim();
      if (/^https?:\\/\\//i.test(v) && v.length < 500) add(v, (el.innerText||'').trim().slice(0,80));
    }
  });
  return Array.from(urls.entries()).map(([url, title]) => ({url, title})).slice(0, 40);
}
"""

CLICK_JS = """
(selectors) => {
  const clicked = [];
  for (const sel of selectors) {
    let nodes;
    if (sel.startsWith('text=')) {
      const re = new RegExp(sel.slice(5).replace(/^\\//,'').replace(/\\/$/,''));
      nodes = Array.from(document.querySelectorAll('div,span,button,a')).filter(el => re.test((el.innerText||'').trim()));
    } else {
      nodes = Array.from(document.querySelectorAll(sel));
    }
    const el = nodes[nodes.length - 1];
    if (el) { el.scrollIntoView({block:'center'}); el.click(); clicked.push(sel); }
  }
  return clicked;
}
"""


async def probe(channel: str, clicks: list[str]) -> None:
    reload_specs()
    pk = f"u_5_{channel}"
    ch = build_channel(channel, profile_key=pk)
    async with channel_page(pk, headless=True) as (_, page):
        await ch._goto(page)
        await ch._dismiss_overlays(page)
        await ch._start_new_chat(page)
        await ch._fill_and_send(page, QUESTION)
        await ch._wait_answer(page, timeout_s=120, idle_settle_ms=4000)

        before = await page.evaluate(EXTRACT_JS)
        print(f"\n=== {channel} before expand: {len(before)} ===")
        print(json.dumps(before[:5], ensure_ascii=False, indent=2))

        # dismiss yuanbao deepsearch overlay
        if channel == "yuanbao":
            for sel in [
                ".hyc-component-deepsearch-cot__think__header-container",
                ".hyc-component-deepsearch-cot",
                ".t-dialog__close",
                "button:has-text('关闭')",
            ]:
                try:
                    loc = page.locator(sel).first
                    if await loc.is_visible(timeout=500):
                        await loc.click(force=True, timeout=1500)
                        await page.wait_for_timeout(400)
                except Exception:
                    pass

        clicked = await page.evaluate(CLICK_JS, clicks)
        print("js clicked:", clicked)
        await page.wait_for_timeout(2500)

        # also try playwright force click
        for sel in clicks:
            try:
                loc = page.locator(sel).last
                if await loc.count() > 0:
                    await loc.click(force=True, timeout=2000)
                    await page.wait_for_timeout(1200)
            except Exception as exc:
                print("force click fail", sel, str(exc)[:120])

        after = await page.evaluate(EXTRACT_JS)
        print(f"=== {channel} after expand: {len(after)} ===")
        print(json.dumps(after[:15], ensure_ascii=False, indent=2))

        cites = await ch._read_citations(page)
        print(f"_read_citations: {len(cites)}")
        for c in cites[:5]:
            print(c)


async def main() -> None:
    await probe("doubao", ["text=/\\d+\\s*篇/", "[class*='reference']"])
    await probe("yuanbao", [".hyc-common-markdown__ref-list__trigger", "text=/\\d+\\s*篇/"])
    await probe("tongyi", ["[class*='reference-wrap']", "[class*='link-title']", "text=/\\d+\\s*篇/"])


if __name__ == "__main__":
    asyncio.run(main())
