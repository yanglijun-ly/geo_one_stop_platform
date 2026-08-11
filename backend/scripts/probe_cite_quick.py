"""Quick citation probe using channel_page."""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.geo.browser import channel_page
from app.services.geo.registry import build_channel
from app.services.geo.config import reload_specs

QUESTION = "游戏账号交易平台有哪些？请列举并引用来源。"

DOM_PROBE_JS = """
(root) => {
  const scope = root || document.body;
  const out = { anchors: [], dataUrls: [], refBlocks: [], toggles: [] };
  const ext = (u) => u && /^https?:\\/\\//i.test(u);
  scope.querySelectorAll('a[href]').forEach((a) => {
    const href = (a.getAttribute('href') || '').trim();
    if (!ext(href)) return;
    out.anchors.push({ href: href.slice(0, 140), text: (a.innerText||'').trim().slice(0,60), testid: a.getAttribute('data-testid')||'', cls: String(a.className||'').slice(0,80) });
  });
  scope.querySelectorAll('[data-url],[data-href],[data-link],[data-src-url]').forEach((el) => {
    const url = el.getAttribute('data-url')||el.getAttribute('data-href')||el.getAttribute('data-link')||el.getAttribute('data-src-url');
    if (!ext(url)) return;
    out.dataUrls.push({ url: url.slice(0,140), tag: el.tagName, cls: String(el.className||'').slice(0,80) });
  });
  ['[class*="reference"]','[class*="search"]','[class*="source"]','[data-testid*="reference"]','[class*="hyc-ref"]','[class*="ref-"]'].forEach((sel) => {
    scope.querySelectorAll(sel).forEach((el, i) => {
      if (i > 6) return;
      out.refBlocks.push({ sel, tag: el.tagName, cls: String(el.className||'').slice(0,80), text: (el.innerText||'').trim().slice(0,100), linkCount: el.querySelectorAll('a[href^="http"]').length });
    });
  });
  scope.querySelectorAll('button, [role="button"], div, span').forEach((el) => {
    const text = (el.innerText||'').trim();
    if (!text || text.length > 36) return;
    if (/参考|来源|资料|搜索|引用|网页/.test(text)) {
      out.toggles.push({ tag: el.tagName, text, cls: String(el.className||'').slice(0,80), testid: el.getAttribute('data-testid')||'' });
    }
  });
  return out;
}
"""


async def main(channel: str) -> None:
    reload_specs()
    pk = f"u_5_{channel}"
    ch = build_channel(channel, profile_key=pk)
    print("channel:", channel, "profile:", pk)

    async with channel_page(pk, headless=True) as (_, page):
        await ch._goto(page)
        state = await ch._detect_login(page)
        print("login:", state.logged_in, state.message)
        if not state.logged_in:
            return
        await ch._dismiss_overlays(page)
        await ch._start_new_chat(page)
        await ch._enable_web_search(page)
        await ch._fill_and_send(page, QUESTION)
        answer = await ch._wait_answer(page, timeout_s=120, idle_settle_ms=3500)
        print("answer_len:", len(answer))

        msg = await ch._last_message_container(page)
        root = msg if msg is not None else page.locator("body")
        handle = await root.element_handle() if msg is not None else None
        dom = await page.evaluate(DOM_PROBE_JS, handle)
        print("DOM in message container:")
        print(json.dumps(dom, ensure_ascii=False, indent=2))

        cites = await ch._read_citations(page)
        print("citations:", len(cites))
        for c in cites[:10]:
            print(" ", c)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "doubao"))
