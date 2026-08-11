"""探测各平台引用 DOM 结构。用法: python scripts/probe_citations.py doubao|yuanbao|tongyi"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.geo.registry import build_channel
from app.services.geo.config import reload_specs

QUESTION = "游戏账号交易平台有哪些？请列举并引用来源。"

DOM_PROBE_JS = """
() => {
  const out = { anchors: [], dataUrls: [], referenceBlocks: [], toggles: [] };
  const isExternal = (href) => href && /^https?:\\/\\//i.test(href);

  document.querySelectorAll('a[href]').forEach((a) => {
    const href = (a.getAttribute('href') || '').trim();
    if (!isExternal(href)) return;
    out.anchors.push({
      href: href.slice(0, 120),
      text: (a.innerText || '').trim().slice(0, 80),
      testid: a.getAttribute('data-testid') || '',
      cls: (a.className || '').toString().slice(0, 120),
    });
  });

  document.querySelectorAll('[data-url],[data-href],[data-link]').forEach((el) => {
    const url = el.getAttribute('data-url') || el.getAttribute('data-href') || el.getAttribute('data-link');
    if (!url || !isExternal(url)) return;
    out.dataUrls.push({
      url: url.slice(0, 120),
      tag: el.tagName,
      cls: (el.className || '').toString().slice(0, 120),
    });
  });

  const refSel = [
    '[class*="reference"]', '[class*="Reference"]', '[class*="ref-list"]',
    '[class*="search-item"]', '[class*="source"]', '[data-testid*="reference"]',
    '[class*="hyc-ref"]', '[class*="citation"]',
  ];
  for (const sel of refSel) {
    document.querySelectorAll(sel).forEach((el, i) => {
      if (i > 8) return;
      out.referenceBlocks.push({
        sel,
        tag: el.tagName,
        cls: (el.className || '').toString().slice(0, 100),
        text: (el.innerText || '').trim().slice(0, 120),
        links: Array.from(el.querySelectorAll('a[href^="http"]')).slice(0, 5).map((a) => ({
          href: a.href.slice(0, 100),
          text: (a.innerText || '').trim().slice(0, 60),
        })),
      });
    });
  }

  document.querySelectorAll('button, [role="button"], a, div, span').forEach((el) => {
    const text = (el.innerText || '').trim();
    if (!text || text.length > 40) return;
    if (/\\d+\\s*个?(参考|来源|网页|资料|搜索)|参考资料|引用来源|搜索来源/.test(text)) {
      out.toggles.push({
        tag: el.tagName,
        text,
        cls: (el.className || '').toString().slice(0, 100),
        testid: el.getAttribute('data-testid') || '',
      });
    }
  });

  out.anchors = out.anchors.slice(-30);
  out.dataUrls = out.dataUrls.slice(0, 20);
  out.referenceBlocks = out.referenceBlocks.slice(0, 25);
  out.toggles = out.toggles.slice(0, 15);
  return out;
}
"""


async def probe(channel: str) -> None:
    reload_specs()
    spec = get_spec(channel)
    if not spec:
        print(f"unknown channel: {channel}")
        return

    ch = WebChatChannel(channel, spec)
    print(f"=== {channel} ({spec.name}) ===")

    result = await ch.ask(
        QUESTION,
        headless=False,
        timeout_s=120,
        idle_settle_ms=3000,
        enable_web_search=True,
        screenshot_on_error=True,
    )
    print("success:", result.success)
    print("citations:", len(result.citations))
    if result.citations:
        for c in result.citations[:5]:
            print(" ", c)
    if result.error:
        print("error:", result.error)


async def probe_dom_only(channel: str, profile_key: str = "u_5_doubao") -> None:
    """已有会话时只发一问并 dump DOM。"""
    from playwright.async_api import async_playwright

    reload_specs()
    if channel != profile_key.split("_", 2)[-1] if profile_key.startswith("u_") else channel:
        pass
    pk = profile_key if profile_key.endswith(channel) or channel in profile_key else f"u_5_{channel}"
    ch = build_channel(channel, profile_key=pk)
    spec = ch.spec

    from app.services.geo.browser import profile_dir

    pdir = profile_dir(ch.profile_key)
    print(f"profile: {pdir} exists={pdir.exists()}")

    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            str(pdir),
            headless=False,
            channel="chrome",
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(spec.entry_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(3000)

        state = await ch._detect_login(page)
        print("logged_in:", state.logged_in, state.message)
        if not state.logged_in:
            print("请先登录后重试")
            await context.close()
            return

        await ch._start_new_chat(page)
        await ch._enable_web_search(page)
        await ch._fill_and_send(page, QUESTION)
        answer = await ch._wait_answer(page, timeout_s=120, idle_settle_ms=3000)
        print("answer_len:", len(answer))

        dom = await page.evaluate(DOM_PROBE_JS)
        print(json.dumps(dom, ensure_ascii=False, indent=2))

        cites = await ch._read_citations(page)
        print("read_citations:", len(cites))
        for c in cites[:8]:
            print(" ", c)

        out = Path("data/screenshots") / f"probe_{channel}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(out), full_page=True)
        print("screenshot:", out)

        await context.close()


if __name__ == "__main__":
    name = (sys.argv[1] if len(sys.argv) > 1 else "doubao").strip()
    pk = (sys.argv[2] if len(sys.argv) > 2 else f"u_5_{name}").strip()
    asyncio.run(probe_dom_only(name, pk))
