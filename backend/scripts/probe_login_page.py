"""登录页选择器探针。

只打开各平台登录页、切到密码登录、确认账号密码输入框还找得到，
不会真的提交，所以不会给账号刷失败记录。平台改版后先跑这个，
比一次次点「登录」试要快得多。选择器定义在各 Publisher 的
password_tab_selectors / username_selector / password_selector 上。

用法：
    python scripts/probe_login_page.py            # 探测三个平台
    python scripts/probe_login_page.py zhihu      # 只探测知乎
    python scripts/probe_login_page.py zhihu --show   # 有头模式，肉眼看
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.browser import persistent_page, take_screenshot  # noqa: E402
from app.services.publish import get_publisher  # noqa: E402
from app.services.publish.browser import BrowserPublisher  # noqa: E402

DEFAULT_PLATFORMS = ["zhihu", "bilibili", "baijiahao"]


async def probe(platform: str, *, headless: bool = True) -> bool:
    publisher = get_publisher(platform)
    if not isinstance(publisher, BrowserPublisher):
        print(f"[skip] {platform} 不是浏览器类平台")
        return True

    # 用一次性 profile，不碰真实登录态
    key = f"_probe_{platform}"
    print(f"\n=== {publisher.name} ===")
    print(f"  登录页 {publisher.login_url}")
    async with persistent_page(key, headless=headless) as (_, page):
        try:
            await page.goto(
                publisher.login_url, wait_until="domcontentloaded", timeout=60_000
            )
        except Exception as exc:  # noqa: BLE001
            print(f"  [FAIL] 打不开登录页：{exc}")
            return False

        await page.wait_for_timeout(3000)
        switched = await publisher.switch_to_password_tab(page)
        print(f"  切到密码登录 tab: {'成功' if switched else '未命中（可能本来就是密码表单）'}")

        ok = True
        for label, selector in (
            ("账号输入框", publisher.username_selector),
            ("密码输入框", publisher.password_selector),
        ):
            try:
                found = await page.locator(selector).first.is_visible(timeout=5000)
            except Exception:  # noqa: BLE001
                found = False
            print(f"  {label}: {'找到' if found else '没找到'}  <- {selector}")
            ok = ok and found

        hit_submit = ""
        for selector in publisher.submit_selectors:
            try:
                if await page.locator(selector).first.is_visible(timeout=1500):
                    hit_submit = selector
                    break
            except Exception:  # noqa: BLE001
                continue
        print(f"  登录按钮: {hit_submit or '没找到（会回退到回车提交）'}")

        if not ok:
            shot = await take_screenshot(page, key, "login_probe")
            print(f"  已截图：{shot}")
        return ok


async def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    headless = "--show" not in sys.argv
    platforms = args or DEFAULT_PLATFORMS

    results = {}
    for platform in platforms:
        try:
            results[platform] = await probe(platform, headless=headless)
        except Exception as exc:  # noqa: BLE001
            print(f"  [ERROR] {exc}")
            results[platform] = False

    print("\n--- 汇总 ---")
    for platform, ok in results.items():
        print(f"  {platform:12} {'选择器可用' if ok else '需要调整选择器'}")


if __name__ == "__main__":
    asyncio.run(main())
