"""探测 GEO 通道当前页面 DOM，确认登录检测选择器是否还有效。"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.async_api import async_playwright  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.services.geo.config import load_specs  # noqa: E402


def _copy_profile(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True, exist_ok=True)

    def ignore_locked(_dir: str, names: list[str]) -> set[str]:
        skip = set()
        for name in names:
            path = Path(_dir) / name
            if not path.is_file():
                continue
            try:
                with open(path, "rb"):
                    pass
            except OSError:
                skip.add(name)
        return skip

    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=ignore_locked)


async def probe(channel: str, *, use_profile: bool = True, headless: bool = True) -> None:
    specs = load_specs()
    spec = specs[channel]
    profile = settings.resolved_browser_profile_dir / channel
    work = settings.resolved_browser_profile_dir / f"_probe_{channel}"
    if use_profile and profile.exists():
        print(f"复制 profile: {profile} -> {work}")
        _copy_profile(profile, work)
        user_data = str(work)
    else:
        user_data = str(work)
        work.mkdir(parents=True, exist_ok=True)

    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=user_data,
            headless=headless,
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(spec.entry_url, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(6_000)
        print("URL:", page.url)

        info = await page.evaluate(
            """() => {
              const pick = (nodes) => [...nodes].map(el => ({
                tag: el.tagName,
                id: el.id,
                role: el.getAttribute('role'),
                placeholder: el.getAttribute('placeholder') || el.getAttribute('data-placeholder') || '',
                className: (el.className || '').toString().slice(0, 100),
                testid: el.getAttribute('data-testid'),
                visible: !!(el.offsetWidth || el.offsetHeight),
                w: el.offsetWidth, h: el.offsetHeight,
              }));
              return {
                title: document.title,
                hasChatInputId: !!document.querySelector('#chat-input'),
                hasSignInForm: !!document.querySelector('.ds-sign-in-form__main, .ds-auth-form-wrapper'),
                textHasLogin: (document.body.innerText || '').includes('登录'),
                candidates: pick(document.querySelectorAll('textarea, [contenteditable=true], [role=textbox]')),
                bodySnippet: (document.body.innerText || '').slice(0, 600),
              };
            }"""
        )
        print(json.dumps(info, ensure_ascii=False, indent=2))

        selectors = [
            spec.logged_in_marker,
            spec.input,
            spec.login_marker,
            "textarea#chat-input",
            "textarea",
            ".ds-sign-in-form__main",
            'text="登录"',
            "text=登录",
            "textarea[placeholder*='DeepSeek']",
            "textarea[placeholder*='发送']",
            "div[contenteditable='true']",
        ]
        for sel in selectors:
            if not sel:
                continue
            try:
                loc = page.locator(sel).first
                count = await page.locator(sel).count()
                vis = await loc.is_visible() if count else False
            except Exception as exc:  # noqa: BLE001
                count, vis = -1, f"err:{exc}"
            print(f"  SEL {sel!r}: count={count} visible={vis}")

        shot = Path("data/screenshots") / f"{channel}_probe_login.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(shot))
        print("screenshot:", shot)
        await context.close()


if __name__ == "__main__":
    ch = sys.argv[1] if len(sys.argv) > 1 else "deepseek"
    headed = "--show" in sys.argv
    asyncio.run(probe(ch, headless=not headed))
